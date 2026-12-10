#!/usr/bin/env python3
"""
Extract per-message sender metadata from PostgreSQL mailing list archives.

    python3 extract-mail.py --append
    python3 extract-mail.py --mbox-dir DIR [--append]

Reads the archive's monthly mbox files, named LIST.YYYYMM or LIST.YYYYMM.mbox
(for example pgsql-hackers.202503), from anywhere under --mbox-dir, and for every year
writes

    data/mail/LIST/YYYY.tsv   message_id  sent_at  from_name  from_address

in PostgreSQL COPY text format, one row per message in archive order:

- message_id is the Message-ID, without angle brackets, as in a
  Discussion: link.
- sent_at is the Date, as YYYY-MM-DD HH:MM:SS +hhmm with the sender's
  offset; if there's no usable Date, when the archive received it, in UTC.
- from_name is the display name in From, decoded; empty if there's none.
- from_address is the address in From.

It also records the months it read in data/mail/LIST/months.tsv, one
month column, YYYY-MM, so a year that's missing months can be told apart
from a quiet one.  It replaces the months of the years it writes and keeps
the others'.

The archive serves a month's mbox file behind a published anti-spam
password, for example

    curl -u archives:antispam -O \
      https://www.postgresql.org/list/pgsql-hackers/mbox/pgsql-hackers.202611

A pgsql-hackers month is about 100MB and takes about a minute.  Without
--append, a year's file is rebuilt from all of that year's mbox files
found under --mbox-dir, so give it every month of the years you want
written; --years limits which are written.  Ten years take about 20
seconds.

With --append, only the months after the last one in months.tsv are read,
and their rows are added to the end of their years' files, starting a
year's file at January.  Without --mbox-dir, it downloads every month
that's over and not yet recorded, to a temporary directory that's removed
afterwards, so once a month is over (better a few days after, since a
message sent at the end of the month can arrive in the next), a plain

    python3 extract-mail.py --append

brings the data up to date.  With --mbox-dir, files for months already
recorded are skipped.  The new months must follow on from the last
recorded one without a gap, and the current month (in UTC) isn't
accepted, since the archive is still adding to it; otherwise nothing is
written.  A message already in the year's file is not added again.  When
it has added something to this repository's data, it then runs
update-people.py.  To redo a recorded month, rebuild its year without
--append.

The archive starts each message with a "From " line whose envelope sender
is a list's owner address (pgsql-hackers-owner+..., or another list's for
a cross-posted message), and only those lines start a message.  The
archive doesn't escape "From " in message bodies, so other lines that look
like the start of a message are part of the message they're in.  Most are
the "From <sha1> Mon Sep 17 00:00:00 2001" line that begins git
format-patch output, 700 to 2,300 a year; the counts behind the 2019-2025
posts took each of those for a message from the patch's author.

A message belongs to the year of the archive file it's in.  The archive
files a message under the UTC month of its Date, except, it seems, when
that's later than when the message arrived.

Encoded words (RFC 2047) are decoded wherever they are, including inside
quotes, where many clients put them, and bytes labelled Latin-1 or another
single-byte charset are read as UTF-8 if they're valid UTF-8.
"Name <address>", "address (Name)" and a bare address are all understood.
Otherwise names are as written: "Zhou, Zhiguo", "Hayato Kuroda (Fujitsu)"
and an address used as a name are left for people.py.  Addresses are
written the way the archive's web pages write them,
tgl(at)sss(dot)pgh(dot)pa(dot)us, including any that appear in a name.
Like the archive's own, that only deters trivial scraping.
"""

import argparse
import base64
import binascii
import codecs
import collections
import concurrent.futures
import datetime
import email.utils
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

COLUMNS = ['message_id', 'sent_at', 'from_name', 'from_address']
ROOT = os.path.dirname(os.path.abspath(__file__))
ARCHIVE = 'https://www.postgresql.org/list/{0}/mbox/{0}.{1}{2:02d}'
# The archive's published anti-spam password; not a secret.
ARCHIVE_AUTH = 'archives:antispam'
MONTH_COLUMNS = ['month']

# The archive starts every message with a "From " line whose envelope sender
# is a list's owner address: pgsql-hackers-owner+archive@lists.postgresql.org
# since late 2017, pgsql-hackers-owner+M292258=...@postgresql.org before.  A
# message cross-posted to another list may carry that list's address.  The
# archive doesn't escape "From " in message bodies, so other lines that look
# like separators, mostly the "From <sha1> Mon Sep 17 00:00:00 2001" that
# starts git format-patch output, are part of the message they're in.
# Separators sometimes follow a base64 line with no blank line between.
SEPARATOR = re.compile(rb'''
    ^From\ ([\w.-]+-owner\+[^@\s]*@(?:lists\.)?postgresql\.org)
    \ +([A-Z][a-z]{2}\ [A-Z][a-z]{2}\ +\d+\ \d\d:\d\d:\d\d\ \d{4})[ \t\r]*$
    ''', re.X | re.M | re.I)
FORMAT_PATCH = re.compile(rb'^From [0-9a-f]{40} Mon Sep 17 00:00:00 2001', re.M)
HEADER_END = re.compile(rb'\r?\n\r?\n')

ENCODED_WORD = re.compile(r'=\?([^?\s]+)\?([QqBb])\?([^?\s]*)\?=')
# Names clients use for charsets that Python spells differently, or that
# are really a superset.
CHARSETS = {
    'gb2312': 'gb18030', 'gbk': 'gb18030', 'x-gbk': 'gb18030',
    'ks_c_5601-1987': 'cp949', 'euc-kr': 'cp949',
    'iso-8859-1': 'cp1252', 'latin1': 'cp1252', 'us-ascii': 'cp1252',
    'iso-8859-8-i': 'iso-8859-8', 'utf8': 'utf-8',
    'unknown-8bit': 'utf-8', 'x-unknown': 'utf-8',
}
# Charsets in which UTF-8 bytes would decode without error, so a mislabelled
# UTF-8 name would silently turn into mojibake.
SINGLE_BYTE = re.compile(r'^(cp125\d|iso8859-\d+|latin-1|koi8-[ru])$')
EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')


def bytes_to_str(raw, charset='utf-8'):
    """Decode bytes in charset, preferring UTF-8 when they're valid UTF-8."""
    charset = CHARSETS.get(charset.lower(), charset.lower())
    try:
        charset = codecs.lookup(charset).name
    except LookupError:
        charset = 'utf-8'
    if charset != 'utf-8' and SINGLE_BYTE.match(charset) and not raw.isascii():
        try:
            return raw.decode('utf-8')
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode(charset)
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode(charset, errors='replace')


def word_bytes(encoding, text):
    if encoding in 'Bb':
        text = text.rstrip('=')
        try:
            return base64.b64decode(text + '=' * (-len(text) % 4))
        except binascii.Error:
            return text.encode('ascii', 'replace')
    return re.sub(rb'=([0-9A-Fa-f]{2})', lambda m: bytes([int(m.group(1), 16)]),
                  text.replace('_', ' ').encode('ascii', 'replace'))


def decode_words(value):
    """
    Decode RFC 2047 encoded words anywhere in value, quotes included.

    Whitespace between two encoded words is dropped, and the bytes of
    adjacent words in the same charset are joined before decoding, since
    some clients split a multibyte character across words.
    """
    parts = []          # [str] or [(charset, bytes)]
    pos = 0
    for m in ENCODED_WORD.finditer(value):
        gap = value[pos:m.start()]
        if gap.strip() or (gap and not parts):
            parts.append(gap)
        charset = m.group(1).split('*')[0].lower()
        raw = word_bytes(m.group(2), m.group(3))
        if parts and isinstance(parts[-1], tuple) and parts[-1][0] == charset:
            parts[-1] = (charset, parts[-1][1] + raw)
        else:
            parts.append((charset, raw))
        pos = m.end()
    parts.append(value[pos:])
    return ''.join(p if isinstance(p, str) else bytes_to_str(p[1], p[0])
                   for p in parts)


def unquote(name):
    name = name.strip()
    if len(name) >= 2 and name[0] == name[-1] == '"':
        name = re.sub(r'\\(.)', r'\1', name[1:-1])
    return name.strip()


def split_from(value):
    """
    Return (name, address) from a raw From header, before decoding, so
    that an encoded or quoted comma can't confuse the split.  Handles
    'Name <addr>', '<addr>', 'addr (Name)' and a bare 'addr'.
    """
    value = value.strip()
    m = re.match(r'^(.*)<([^<>]*)>\s*$', value)
    if m:
        return unquote(m.group(1)), m.group(2).strip()
    m = re.match(r'^(\S+)\s*\((.*)\)\s*$', value)
    if m:
        return unquote(m.group(2)), m.group(1)
    return '', value


def obfuscate(text):
    """Write addresses the way the archive's web pages do."""
    return EMAIL.sub(lambda m: m.group(0).replace('@', '(at)').replace('.', '(dot)'),
                     text)


def parse_headers(block):
    """Return {lowercased name: first value} from a raw header block."""
    headers = {}
    for line in re.split(r'\r?\n(?![ \t])', bytes_to_str(block)):
        name, colon, value = line.partition(':')
        if colon and name and ' ' not in name.strip():
            headers.setdefault(name.strip().lower(), ' '.join(value.split()))
    return headers


def sent_at(date, received):
    """
    Return the Date header as 'YYYY-MM-DD HH:MM:SS +hhmm', keeping the
    sender's offset, or the archive's receipt time in UTC if there's no
    usable Date.
    """
    try:
        when = email.utils.parsedate_to_datetime(date)
    except (TypeError, ValueError, IndexError):
        when = None
    if when is None:
        return received.strftime('%Y-%m-%d %H:%M:%S +0000'), False
    return when.strftime('%Y-%m-%d %H:%M:%S ') + (when.strftime('%z') or '+0000'), True


def parse_mbox(path):
    """
    Return (rows, stats) for one month's mbox file, rows in file order.
    """
    with open(path, 'rb') as f:
        data = f.read()
    stats = collections.Counter()
    stats['format-patch lines'] = len(FORMAT_PATCH.findall(data))
    rows = []
    separators = list(SEPARATOR.finditer(data))
    if data.strip() and not separators:
        raise RuntimeError(f'{path}: no message separators found')
    for i, m in enumerate(separators):
        stats['messages'] += 1
        limit = separators[i + 1].start() if i + 1 < len(separators) else len(data)
        end = HEADER_END.search(data, m.end(), limit)
        headers = parse_headers(data[m.end():end.start() if end else limit])
        received = datetime.datetime.strptime(
            ' '.join(m.group(2).decode().split()), '%a %b %d %H:%M:%S %Y')
        when, dated = sent_at(headers.get('date', ''), received)
        if not dated:
            stats['no usable Date'] += 1
        message_id = headers.get('message-id', '')
        mid = re.search(r'<([^<>]*)>', message_id)
        message_id = (mid.group(1) if mid else message_id).strip()
        if not message_id:
            stats['no Message-ID'] += 1
        if 'from' not in headers:
            stats['no From'] += 1
        name, address = split_from(headers.get('from', ''))
        rows.append([message_id, when,
                     obfuscate(decode_words(name)), obfuscate(address)])
    return rows, stats


def escape(value):
    return (value.replace('\\', '\\\\').replace('\t', '\\t')
            .replace('\n', '\\n').replace('\r', '\\r'))


def write_tsv(path, columns, rows, append=False):
    """Write rows to path, or add them to its end if append and it exists."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    append = append and os.path.exists(path)
    with open(path, 'a' if append else 'w', encoding='utf-8', newline='\n') as f:
        if not append:
            f.write('\t'.join(columns) + '\n')
        for row in rows:
            f.write('\t'.join(escape(v) for v in row) + '\n')


def read_ids(path):
    """Return the escaped message_ids in an existing year's file."""
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    if not lines or lines[0].split('\t') != COLUMNS:
        sys.exit(f'{path}: expected a header row {COLUMNS}')
    return {line.split('\t', 1)[0] for line in lines[1:]}


def collect(parsed, seen):
    """
    Return (rows, stats) for a year's months, given each month's
    parse_mbox result in order, leaving out messages whose escaped
    message_id is in seen and adding the others' to it.
    """
    rows = []
    stats = collections.Counter()
    for month_rows, month_stats in parsed:
        stats.update(month_stats)
        for row in month_rows:
            # The archive files each message once, but guard anyway.
            key = escape(row[0])
            if key and key in seen:
                stats['duplicates dropped'] += 1
                continue
            seen.add(key)
            rows.append(row)
    return rows, stats


def report(label, rows, stats, note=''):
    print(f'{label}: {len(rows)} messages'
          + ''.join(f', {n} {k}' for k, n in sorted(stats.items())
                    if k != 'messages')
          + note, file=sys.stderr)


def download(mailing_list, year, month, directory):
    """Download one month's mbox file into directory."""
    url = ARCHIVE.format(mailing_list, year, month)
    auth = base64.b64encode(ARCHIVE_AUTH.encode()).decode()
    request = urllib.request.Request(url, headers={'Authorization': f'Basic {auth}'})
    path = os.path.join(directory, f'{mailing_list}.{year}{month:02d}')
    print(f'downloading {url} ... ', end='', file=sys.stderr, flush=True)
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            kind = response.headers.get_content_type()
            if kind != 'application/mbox':
                sys.exit(f'got {kind}, not an mbox file')
            with open(path, 'wb') as f:
                shutil.copyfileobj(response, f, 1 << 20)
                size = f.tell()
    except (urllib.error.URLError, OSError) as e:
        sys.exit(f'failed: {e}')
    if not size:
        sys.exit('the file is empty')
    print(f'{size / 1e6:.0f}MB', file=sys.stderr)


def parse_all(paths):
    with concurrent.futures.ProcessPoolExecutor(os.cpu_count()) as pool:
        return dict(zip(paths, pool.map(parse_mbox, paths)))


def find_mboxes(directory, mailing_list):
    """Return {year: [(month, path)]} for LIST.YYYYMM[.mbox] files under directory."""
    name = re.compile(re.escape(mailing_list) + r'\.(\d{4})(\d\d)(?:\.mbox)?$')
    found = collections.defaultdict(list)
    for root, _, files in os.walk(directory):
        for f in files:
            m = name.match(f)
            if m:
                found[int(m.group(1))].append((int(m.group(2)), os.path.join(root, f)))
    for months in found.values():
        months.sort()
        dups = [m for m, n in collections.Counter(m for m, _ in months).items() if n > 1]
        if dups:
            sys.exit(f'more than one file for months {dups} of a year')
    return found


def read_months(path):
    """Return the YYYY-MM values in an existing months.tsv, or []."""
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    if not lines or lines[0].split('\t') != MONTH_COLUMNS:
        sys.exit(f'{path}: expected a header row {MONTH_COLUMNS}')
    return lines[1:]


def rebuild(args, months_path):
    """Rewrite the chosen years' files from all of their months' files."""
    found = find_mboxes(args.mbox_dir, args.list)
    years = sorted(y for y in found if not args.years or y in args.years)
    if not years:
        sys.exit(f'no {args.list}.YYYYMM files found under {args.mbox_dir}')
    parsed = parse_all([p for y in years for _, p in found[y]])

    loaded = [m for m in read_months(months_path) if int(m[:4]) not in years]
    for year in years:
        loaded += [f'{year}-{m:02d}' for m, _ in found[year]]
    for year in years:
        rows, stats = collect([parsed[p] for _, p in found[year]], set())
        write_tsv(os.path.join(args.data, 'mail', args.list, f'{year}.tsv'),
                  COLUMNS, rows)
        missing = sorted(set(range(1, 13)) - {m for m, _ in found[year]})
        report(year, rows, stats,
               f'; no file for months {missing}' if missing else '')
    write_tsv(months_path, MONTH_COLUMNS, [[m] for m in sorted(loaded)])


def following(year, month):
    return year + month // 12, month % 12 + 1


def append(args, months_path):
    """
    Add the months after the last one recorded to their years' files,
    downloading them if there's no --mbox-dir.  Return whether it added
    any.
    """
    recorded = read_months(months_path)
    if not recorded:
        sys.exit(f'{months_path}: no months recorded, so nothing to append to')
    last = tuple(int(x) for x in max(recorded).split('-'))
    if args.mbox_dir:
        append_from(args, find_mboxes(args.mbox_dir, args.list),
                    months_path, recorded, last)
        return True
    now = datetime.datetime.now(datetime.timezone.utc)
    wanted = []
    month = following(*last)
    while month < (now.year, now.month):
        wanted.append(month)
        month = following(*month)
    if not wanted:
        print(f'{args.list} is up to date: the last month recorded is '
              f'{max(recorded)}', file=sys.stderr)
        return False
    with tempfile.TemporaryDirectory() as directory:
        for year, month in wanted:
            download(args.list, year, month, directory)
        append_from(args, find_mboxes(directory, args.list),
                    months_path, recorded, last)
    return True


def append_from(args, found, months_path, recorded, last):
    """Add the months in found after last to their years' files."""
    months = sorted((y, m, p) for y, ms in found.items() for m, p in ms)
    new = [(y, m, p) for y, m, p in months if (y, m) > last]
    if len(new) < len(months):
        n = len(months) - len(new)
        print(f'skipping {n} file{"s" if n > 1 else ""} for months up to '
              f'{max(recorded)}, already recorded', file=sys.stderr)
    if not new:
        sys.exit(f'no {args.list}.YYYYMM files found under {args.mbox_dir} '
                 f'for months after {max(recorded)}')

    # Check everything before writing anything.
    expected = last
    for y, m, _ in new:
        expected = following(*expected)
        if (y, m) != expected:
            sys.exit(f'no file for {expected[0]}-{expected[1]:02d}, '
                     f'which comes before {y}-{m:02d}')
    now = datetime.datetime.now(datetime.timezone.utc)
    if (y, m) >= (now.year, now.month):
        sys.exit(f'{y}-{m:02d} is not over yet')
    years = sorted({y for y, _, _ in new})
    paths = {}
    for year in years:
        path = os.path.join(args.data, 'mail', args.list, f'{year}.tsv')
        first = min(m for y, m, _ in new if y == year)
        if os.path.exists(path) != (first > 1):
            sys.exit(f'{path} {"exists" if first == 1 else "is missing"}, '
                     f'but the last month recorded is {max(recorded)}')
        paths[year] = path

    parsed = parse_all([p for _, _, p in new])
    for year in years:
        path = paths[year]
        seen = read_ids(path) if os.path.exists(path) else set()
        year_new = [(m, p) for y, m, p in new if y == year]
        rows, stats = collect([parsed[p] for _, p in year_new], seen)
        write_tsv(path, COLUMNS, rows, append=True)
        report(', '.join(f'{year}-{m:02d}' for m, _ in year_new), rows, stats)
    write_tsv(months_path, MONTH_COLUMNS,
              [[m] for m in sorted(recorded + [f'{y}-{m:02d}' for y, m, _ in new])])


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
    parser.add_argument('--mbox-dir',
                        help='directory to search for LIST.YYYYMM mbox files; '
                             'with --append, the default is to download them')
    parser.add_argument('--list', default='pgsql-hackers',
                        help='mailing list (default: pgsql-hackers)')
    parser.add_argument('--data', default='data',
                        help='output directory (default: data)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--years', type=int, nargs='+',
                      help='only write these years')
    mode.add_argument('--append', action='store_true',
                      help='add the months after the last one recorded '
                           'to the ends of their years\' files')
    args = parser.parse_args()
    if not args.mbox_dir and not args.append:
        parser.error('--mbox-dir is required without --append')

    months_path = os.path.join(args.data, 'mail', args.list, 'months.tsv')
    if not args.append:
        rebuild(args, months_path)
    elif append(args, months_path):
        # update-people.py reads this repository's data, so it has nothing
        # new to find if the data was written somewhere else.
        if os.path.realpath(args.data) != os.path.realpath(os.path.join(ROOT, 'data')):
            print('not running update-people.py, since --data is not this '
                  "repository's data directory", file=sys.stderr)
        else:
            subprocess.run([sys.executable, os.path.join(ROOT, 'update-people.py')],
                           check=True)


if __name__ == '__main__':
    main()
