#!/usr/bin/env python3
"""
Write the yearly report figures as JSON.

    python3 export-json.py -o contributions.json

The same figures as export-db.py's top_authors, top_opp_committers and
top_senders views, with every row, plus two that have no view: authors'
lines shared among all of a commit's authors, and credits other than
authorship.  Also what the data covers: the latest commit, and which
months of each list's archive were read; and about each person with a
URL-Name, what doesn't fit in the yearly rows; and what each commit
counted for.  Leaving rows out, and saying so, is up to whatever shows
them.

    {"generated": ..., "latest_commit": {"hash": ..., "committed_at": ...},
     "mail": {"pgsql-hackers": {"months": ["2016-01", ...]}},
     "people": {"robert-haas": {"person", "name", "former_url_names", "addresses",
                                "committer": {"first": {"hash", "committed_at"},
                                              "last": {"hash", "committed_at"}},
                                "recognized": {"section", "username"}}},
     "commits": {"d31084e9d11": {"year", "committed_at", "subject", "insertions",
                                 "lines", "adjustment": {"kind", ...}, "reverts",
                                 "committer", "for_others",
                                 "authors": [{"person", "name", "lines"}],
                                 "mentions": [{"tag", "person"}]}},
     "years": {"2025": {
       "commits": {"count", "first", "last", "complete",
                   "authors": [{"person", "name", "lines", "commits", "committer"}],
                   "shared_authors": [{"person", "name", "lines", "commits", "committer"}],
                   "for_others": [{"person", "name", "lines", "commits"}],
                   "mentions": [{"person", "name", "mentions", "tags": {tag: n}}]},
       "mail": {"pgsql-hackers": {"count", "months", "complete",
                                  "senders": [{"person", "name", "messages"}]}}}}}

- authors is top_authors, for_others is top_opp_committers, and senders is
  top_senders, without the percentages, which are left to whatever shows
  them.  committer is false where top_authors shows [*].
- shared_authors splits each commit's lines among all of its authors.
  Counting up from the last, the authors are weighted 1, 2, 3 and so on,
  and the weight is doubled for an Author tag (rather than
  Co-authored-by), so Author: A, Author: B, Co-authored-by: C gives A
  6/11 of the lines, B 4/11 and C 1/11.  Shares are rounded down and the
  lines left over go one each to the authors listed first.  Each author
  is credited with the whole commit in commits.
- mentions counts each person's values in the tags that credit people
  other than authors (people.PERSON_TAGS), by tag.  A value that
  identifies no one, or no one in particular, isn't counted.
- person is the person id, or null for "(no one)" and "(unidentified)".
  Since it's a Canonical: value, it includes the person's address if they
  have one.
- complete says whether the year is over: for commits, whether there are
  commits from a later year; for mail, whether all twelve months were
  read.  A mail count leaves out messages from what isn't a person, as
  senders does.
- people is keyed by current URL-Name; person is the id the yearly rows
  use.  addresses are those people.txt lists for them, in its order,
  written as in data/mail.  committer gives the first and last commits
  they made, or is null if they've made none.  recognized gives the
  section of the Recognized Contributors page they're listed in, as in
  data/recognized-contributors.tsv, and their postgresql.org username or
  null; it's null if they aren't listed, or their listing can't be
  matched to them by address or name.
- commits has every commit, oldest first, each on a line of its own.
  lines is its credited lines as counted in its year, so a revert in a
  later year doesn't take them away; insertions is the lines git counts.
  adjustment is the line adjustment in effect, its kind and details as in
  data/line-adjustments, or null.  reverts says whether it reverts other
  commits.  committer is the person id of who made it, or null.  authors
  are its authors as weighted for shared_authors, the primary author
  first, each with their share of the lines; for an author who can't be
  identified, person is null and name is the name in the tag.
  for_others says whether it's counted in for_others, for committer.
  mentions are the credits it's counted for in mentions.
"""

import argparse
import collections
import datetime
import glob
import json
import os
import sys

import commitdata
import figures
import people

MONTH_COLUMNS = ['month']
CONTRIBUTOR_COLUMNS = ['section', 'username', 'name', 'address']


def ranked(counts, key, names):
    """
    Rows for {person id or None: {key: n, ...}}, most first, ties broken
    by the rest of the counts and then by name.
    """
    rows = [{'person': pid, 'name': names(pid), **c} for pid, c in counts.items()]
    rows.sort(key=lambda r: ([-r[k] for k in key], r['name']))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
    parser.add_argument('-o', '--output', help='file to write (default: standard output)')
    args = parser.parse_args()

    root = commitdata.ROOT
    data = commitdata.load(root)
    p = people.load(root)
    if p.problems:
        for problem in p.problems:
            print(problem, file=sys.stderr)
        sys.exit('people.txt has problems; run check-people.py')

    def name(pid, nobody):
        return p.persons[pid].name if pid else nobody

    years = collections.defaultdict(dict)
    f = figures.commits(data, p)
    latest = next(reversed(data.commits.values()))

    for year, (first, last, n) in f.spans.items():
        rows = ranked(f.authors[year], ['lines', 'commits'],
                      lambda pid: name(pid, '(no one)'))
        shared_rows = ranked(f.shared[year], ['lines', 'commits'],
                             lambda pid: name(pid, '(no one)'))
        for r in rows + shared_rows:
            since = f.committed.get(r['person'])
            r['committer'] = since is not None and since[0].year <= year
        years[year]['commits'] = {
            'count': n,
            'first': first.committed_at.isoformat(sep=' '),
            'last': last.committed_at.isoformat(sep=' '),
            'complete': year < latest.year,
            'authors': rows,
            'shared_authors': shared_rows,
            'for_others': ranked(f.for_others[year], ['lines', 'commits'],
                                 lambda pid: name(pid, None)),
            'mentions': ranked(f.mentions[year], ['mentions'],
                               lambda pid: name(pid, None)),
        }

    mail = {}
    for directory in sorted(glob.glob(os.path.join(root, 'data', 'mail', '*'))):
        mailing_list = os.path.basename(directory)
        months_path = os.path.join(directory, 'months.tsv')
        if not os.path.exists(months_path):
            sys.exit(f'{months_path} is missing; rerun extract-mail.py')
        months = [m for _, (m,) in commitdata.read_tsv(months_path, MONTH_COLUMNS, root)]
        mail[mailing_list] = {'months': months}
        for path in sorted(glob.glob(os.path.join(directory, '[0-9]' * 4 + '.tsv'))):
            year = int(os.path.basename(path)[:4])
            n, senders = figures.senders(path, p, root)
            loaded = [m for m in months if m.startswith(f'{year}-')]
            years[year].setdefault('mail', {})[mailing_list] = {
                'count': n,
                'months': loaded,
                'complete': len(loaded) == 12,
                'senders': ranked(senders, ['messages'],
                                  lambda pid: name(pid, '(unidentified)')),
            }

    recognized = {}
    path = os.path.join(root, 'data', 'recognized-contributors.tsv')
    for _, (section, username, cname, address) in commitdata.read_tsv(path, CONTRIBUTOR_COLUMNS, root):
        # The page writes addresses as "jd at example.com".
        pid, _ = p.resolve(cname, address.replace(' at ', '@') if address else None)
        if pid:
            recognized.setdefault(pid, {'section': section, 'username': username or None})

    def author_name(value, pid):
        return name(pid, None) or people.clean_name(value)

    commits = {}
    for h, cr in f.credits.items():
        c = cr.commit
        commits[h] = {
            'year': c.year,
            'committed_at': c.committed_at.isoformat(sep=' '),
            'subject': c.subject,
            'insertions': c.insertions,
            'lines': cr.lines,
            'adjustment': c.adjustment and {'kind': c.adjustment.kind, **c.adjustment.details},
            'reverts': c.is_revert,
            'committer': cr.committer,
            'for_others': cr.for_others,
            'authors': [{'person': pid, 'name': author_name(v, pid), 'lines': n}
                        for v, pid, n in cr.authors],
            'mentions': [{'tag': tag, 'person': pid} for tag, pid in cr.mentions],
        }

    def commit_ref(c):
        return {'hash': c.hash, 'committed_at': c.committed_at.isoformat(sep=' ')}

    persons = {}
    for pid, person in sorted(p.persons.items(), key=lambda kv: kv[1].url_names[:1]):
        if person.url_names and person.kind != 'none':
            committed = f.committed.get(pid)
            persons[person.url_names[0]] = {
                'person': pid,
                'name': person.name,
                'former_url_names': person.url_names[1:],
                'addresses': list(dict.fromkeys(people.obfuscate(a)
                                                for _, a in person.identities if a)),
                'committer': committed and {'first': commit_ref(committed[0]),
                                            'last': commit_ref(committed[1])},
                'recognized': recognized.get(pid),
            }

    result = {
        'generated': datetime.datetime.now(datetime.timezone.utc)
                     .isoformat(sep=' ', timespec='seconds'),
        'latest_commit': {'hash': latest.hash,
                          'committed_at': latest.committed_at.isoformat(sep=' ')},
        'mail': mail,
        'people': persons,
        'commits': commits,
        'years': {str(y): years[y] for y in sorted(years)},
    }
    # A commit to a line, or there'd be a million of them.
    text = json.dumps({**result, 'commits': None}, ensure_ascii=False, indent=1)
    lines = ',\n'.join(f'  {json.dumps(h)}: {json.dumps(c, ensure_ascii=False, separators=(",", ":"))}'
                       for h, c in commits.items())
    text = text.replace('\n "commits": null', f'\n "commits": {{\n{lines}\n }}', 1)
    out = open(args.output, 'w', encoding='utf-8') if args.output else sys.stdout
    out.write(text + '\n')
    if args.output:
        out.close()


if __name__ == '__main__':
    main()
