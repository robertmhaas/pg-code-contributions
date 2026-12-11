#!/usr/bin/env python3
"""
List credit given in a year's commit messages that the commits' tags, after
tag fixes, don't carry: candidates for tag fixes, to be judged by hand.

usage: python3 -B tools/prose-credits.py PGSQL YEAR

PGSQL is a PostgreSQL clone with the year's commits.  Only sentences with
credit wording ("per suggestion from", "reported by", "tweaks by me",
"thanks to") are parsed, with tools/legacy-import/roles.py.  Each is shown
with what the parse proposes and whether the person already has some other
tag ("has reviewed-by") or is the committer ("self"); "??" marks a credit
sentence that didn't parse.  Expect false hits from sentences like "the
position reported by GetStandbyFlushRecPtr()".
"""
import collections
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.path.insert(0, REPO + '/tools/legacy-import')
import commitdata
import people
import roles

PERSON_TAGS = {'author', 'co-authored-by', 'reviewed-by', 'reported-by',
               'tested-by', 'suggested-by', 'diagnosed-by'}
CREDIT = re.compile(
    r"(?i:report|review|test|diagnos|analy[sz]|suggest|propos|idea|patch|fix|investigat|spotted|noticed|pointed out|"
    r"found|discovered|noted|complain|gripe|written|author|help|input|feedback|research|identified|traced|tracked|"
    r"isolat|reproduc|work|edit|tweak|revis|adjust|rework|polish)\w*\s+(?:\([^)]*\)\s+)?(?i:by|from)\s+[A-Z]"
    r"|\b[Pp]er\s+(?:a\s+|the\s+)?(?:(?:bug\s+)?reports?|suggestions?|complaints?|gripes?|ideas?|analysis)?\s*(?:by|from|of)?\s*[A-Z][a-z]"
    r"|\b[Tt]hanks to\s+[A-Z]|\bby me\b|\bcredit")


def messages(pgsql, hashes):
    out = subprocess.run(['git', '-C', pgsql, 'log', '--no-walk=unsorted',
                          '--format=%x01%h%x02%B', *hashes],
                         capture_output=True, text=True, check=True).stdout
    msgs = {}
    for chunk in out.split('\x01')[1:]:
        h, body = chunk.split('\x02', 1)
        msgs[h[:11]] = body
    return msgs


def main():
    pgsql, year = sys.argv[1], int(sys.argv[2])
    data = commitdata.load(REPO)
    p = people.load(REPO)
    commits = [c for c in data.commits.values() if c.year == year]
    msgs = {}
    for i in range(0, len(commits), 200):
        msgs.update(messages(pgsql, [c.hash for c in commits[i:i + 200]]))

    def ident(value):
        pid, _ = p.resolve_value(value)
        return pid

    for c in commits:
        body = msgs[c.hash].split('\n', 1)[1] if '\n' in msgs[c.hash] else ''
        tags = [(commitdata.tag_key(t), v) for t, v in c.tags
                if commitdata.tag_key(t) in PERSON_TAGS]
        have = collections.defaultdict(set)     # pid or folded name -> tag keys
        for k, v in tags:
            have[ident(v) or roles.fold(roles.bare(v))].add(k)
            have[roles.fold(roles.bare(v))].add(k)
        has_author = any(k in ('author', 'co-authored-by') for k, _ in tags)
        out = []
        for para in re.split(r'\n\s*\n', body):
            for sent in roles.sentences(para):
                # "Yugo Nagata." or "Andres Freund, Noah Misch, Tom Lane":
                # nothing but names of people we know
                names = roles.people(sent, c.git_author)
                bare_names = bool(names) and all(
                    ident(n) and ('<' in n or all(w[0].isupper() or w in roles.PARTICLES
                                                  for w in roles.bare(n).split()))
                    for n in names)
                if not CREDIT.search(sent) and not bare_names:
                    continue
                result, confident, used, reasons = roles.parse(sent, c.git_author)
                found = []
                for tag, who, gloss in result:
                    key = tag.lower()
                    if who == c.git_author and key == 'author' and not has_author:
                        continue        # the default already credits the committer
                    pid = ident(who)
                    f = roles.fold(roles.bare(who))
                    got = have.get(pid, set()) | have.get(f, set())
                    if not got:
                        # a first name or surname alone: match a tag's words
                        for hk, keys in have.items():
                            if hk and f and (f in hk.split() or hk in f.split()):
                                got |= keys
                    if key in got:
                        continue
                    self_credit = roles.fold(roles.bare(who)) == roles.fold(c.git_author)
                    note = ('self ' if self_credit else '') + ('has ' + ','.join(sorted(got)) if got else 'not in tags')
                    found.append(f'    {tag}\t{who}' + (f' ({gloss})' if gloss else '') + f'\t[{note}]')
                probs = [f'    ?? {r}: {t}' for r, t in reasons
                         if r in ('names not parsed', 'unassigned name', 'dropped name', 'unknown role', 'nothing parsed')]
                if found or (probs and not result):
                    out.append(f'  > {sent}')
                    out += found + (probs if not result else [])
        if out:
            print(f'{c.hash} {c.git_author} | {c.subject}')
            for t in c.tags:
                if commitdata.tag_key(t[0]) in PERSON_TAGS:
                    print(f'      tag {t[0]}: {t[1]}')
            print('\n'.join(dict.fromkeys(out)))


if __name__ == '__main__':
    main()
