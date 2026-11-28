#!/usr/bin/env python3
"""
Add what commits and mail say about people to people.txt.

Every name and address in the data (git authors, person tags and mail
senders, oldest first) is looked up, and only what's new is added:

- a new name at a known address joins that address's person;
- a new address joins the one person with that name, or else starts a new
  person, even when several people already have the name;
- a full name seen without an address that no one has starts a new
  person, as does one that several people have, unless one of them lists
  it on its own.

One-word names start no one.  Nothing is ever merged, moved or removed,
so a split made by hand stays split; merging is done by editing the file.

Then everyone who has contributed enough since URL_NAME_SINCE and has no
URL-Name gets one, made from their Canonical name by people.url_name().
Enough is, by first-author lines, by shared lines, by non-author
mentions or by messages to MAIL_LIST, at least the first number of
URL_NAME_RULES in some year or the second in all those years together.
A name that's taken, current or former, or that has no ASCII form is
reported instead, for someone to choose one by hand.
"""

import argparse
import collections
import glob
import os
import sys

import commitdata
import figures
import people

# Author tags from before 2016 haven't all been extracted by hand yet, so
# authorship before then doesn't count.
URL_NAME_SINCE = 2016
MAIL_LIST = 'pgsql-hackers'
URL_NAME_RULES = {      # (in a year, in total)
    'lines (1st)': (500, 1000),
    'lines (share)': (500, 1000),
    'mentions': (10, 20),
    'messages': (100, 200),
}


def split_blocks(text):
    """(header blocks, stanza blocks) of people.txt, each a list of lines."""
    blocks = [b.split('\n') for b in text.strip('\n').split('\n\n') if b.strip()]
    first = next((i for i, b in enumerate(blocks)
                  if any(l.startswith('Canonical:') for l in b)), len(blocks))
    return blocks[:first], blocks[first:]


def canonical(block):
    return next(l for l in block if l.startswith('Canonical:'))[len('Canonical:'):].strip()


def sort_key(value):
    name, address = people.parse_identity(value)
    return people.fold(name or address or ''), address or ''


def deserving(data, p, root):
    """The ids of the people who have contributed enough for a URL-Name."""
    counts = collections.defaultdict(lambda: collections.defaultdict(dict))  # pid: what: {year: n}
    f = figures.commits(data, p)
    for year in f.spans:
        if year < URL_NAME_SINCE:
            continue
        for what, rows, key in (('lines (1st)', f.authors, 'lines'),
                                ('lines (share)', f.shared, 'lines'),
                                ('mentions', f.mentions, 'mentions')):
            for pid, r in rows[year].items():
                counts[pid][what][year] = r[key]
    for path in glob.glob(os.path.join(root, 'data', 'mail', MAIL_LIST, '[0-9]' * 4 + '.tsv')):
        year = int(os.path.basename(path)[:4])
        if year >= URL_NAME_SINCE:
            for pid, r in figures.senders(path, p, root)[1].items():
                counts[pid]['messages'][year] = r['messages']
    return {pid for pid, c in counts.items() if pid and any(
        max(c[what].values(), default=0) >= in_year or sum(c[what].values()) >= in_total
        for what, (in_year, in_total) in URL_NAME_RULES.items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
    parser.add_argument('--dry-run', action='store_true',
                        help="print what would be added, but don't change people.txt")
    args = parser.parse_args()

    root = commitdata.ROOT
    path = os.path.join(root, people.REGISTRY)
    p = people.load(root)
    if p.problems:
        for problem in p.problems:
            print(problem, file=sys.stderr)
        sys.exit('people.txt has problems; fix them first')

    added = {}          # person id: [Alternate values]
    created = []        # Canonical values

    def create(name, address):
        value = people.identity_text(name, address)
        if value in p.persons:
            return      # can only be a name-only person already there
        p.add_person(people.Person(value, name, address, 'person', [(name, address)], 'new'))
        created.append(value)

    def add(pid, name, address):
        p.index(pid, name, address)
        added.setdefault(pid, []).append(people.identity_text(name, address))

    data = commitdata.load(root)
    observations = sorted(people.observations(root, data), key=lambda o: (o[0], o[1], o[4]))
    for when, source, name, address, ref in observations:
        nodes = people.name_nodes(name)
        node = nodes[0] if nodes else None
        full = node is not None and node[0] == 'n'
        if address:
            pid = p.by_address.get(address)
            if pid is None and full and len(p.by_name.get(node, ())) == 1:
                pid = next(iter(p.by_name[node]))
            if pid is None:
                create(name if node else '', address)
            elif node and (node, address) not in p.pairs[pid]:
                add(pid, name, address)
        elif full:
            if p.by_bare_name.get(node) or len(p.by_name.get(node, ())) == 1:
                continue
            create(name, None)

    named = {}          # person id: new URL-Name
    for pid in sorted(deserving(data, p, root), key=sort_key):
        person = p.persons[pid]
        if person.url_names:
            continue
        u = people.url_name(person.name)
        if u is None:
            print(f'{pid!r} needs a URL-Name, but their name has no ASCII form; '
                  'add one by hand', file=sys.stderr)
        elif u in p.by_url_name:
            print(f'{pid!r} needs a URL-Name, but {u!r} belongs to '
                  f'{p.by_url_name[u]!r}; add one by hand', file=sys.stderr)
        else:
            p.by_url_name[u] = pid
            named[pid] = u

    count = sum(len(v) for v in added.values())
    print(f'{count} names and addresses added to {len(added)} people; '
          f'{len(created)} new people; {len(named)} new URL-Names', file=sys.stderr)
    if args.dry_run:
        for pid, values in added.items():
            print(f'{pid}: + ' + '; '.join(values))
        for value in created:
            print(f'new: {value}')
        for pid, u in named.items():
            print(f'{pid}: URL-Name {u}')
        return
    if not added and not created and not named:
        return

    with open(path, encoding='utf-8') as f:
        header, stanzas = split_blocks(f.read())
    for block in stanzas:     # people already in the file; new ones get theirs below
        pid = canonical(block)
        # URL-Names come last, so new names and addresses go before them.
        at = next((i for i, l in enumerate(block) if l.startswith('URL-Name:')), len(block))
        block[at:at] = [f'Alternate: {v}' for v in added.get(pid, [])]
        if pid in named:
            block.append(f'URL-Name: {named[pid]}')
    for value in created:
        key = sort_key(value)
        at = next((i for i, b in enumerate(stanzas) if sort_key(canonical(b)) > key), len(stanzas))
        stanzas.insert(at, [f'Canonical: {value}']
                       + [f'Alternate: {v}' for v in added.get(value, [])]
                       + ([f'URL-Name: {named[value]}'] if value in named else []))
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n\n'.join('\n'.join(b) for b in header + stanzas) + '\n')


if __name__ == '__main__':
    main()
