"""
Count who wrote, committed, was credited with and sent what, by year.

    import figures
    c = figures.commits(data, p)        # data from commitdata, p from people
    c.authors[year][pid]                # {'lines', 'commits'}, by primary author
    c.shared[year][pid]                 # {'lines', 'commits'}, lines shared among authors
    c.for_others[year][pid]             # {'lines', 'commits'}, committed for someone else
    c.mentions[year][pid]               # {'mentions', 'tags': {tag: n}}
    c.spans[year]                       # (first commit, last commit, count)
    c.committed[pid]                    # (first commit, last commit) they made
    c.credits[hash]                     # a Credit: what one commit counted for
    figures.senders(path, p, root)      # (count, {pid: {'messages'}}) for a year of mail

pid is a person id, or None for commits or messages no one in particular
can be credited with.  export-json.py describes the figures.
"""

import collections
import dataclasses
import datetime

import commitdata
import people

MENTION_TAGS = [t for t in people.PERSON_TAGS
                if commitdata.tag_key(t) not in commitdata.AUTHOR_TAGS]


def shares(lines, weights):
    """
    lines split in proportion to weights, rounded down, with what's left
    over going one each to the first.
    """
    total = sum(weights)
    split = [lines * w // total for w in weights]
    for i in range(lines - sum(split)):
        split[i] += 1
    return split


def weighted_authors(p, commit):
    """
    [(value, person id or None, weight)] for a commit's authors, as
    described for shared_authors in export-json.py.
    """
    tagged = [(commitdata.tag_key(t) == 'author', v) for t, v in commit.tags
              if commitdata.tag_key(t) in commitdata.AUTHOR_TAGS]
    found = [(is_author, v, *p.resolve_value(v))
             for is_author, v in tagged or [(False, commit.git_author)]]
    found = [(is_author, v, pid) for is_author, v, pid, status in found if status != 'nobody']
    n = len(found)
    return [(v, pid, (n - i) * (2 if is_author else 1))
            for i, (is_author, v, pid) in enumerate(found)]


def counts(*keys):
    return collections.defaultdict(lambda: collections.defaultdict(
        lambda: {k: 0 for k in keys}))


@dataclasses.dataclass
class Credit:
    commit: object                  # the commitdata.Commit
    lines: int                      # its credited lines, as counted in its year
    committer: str                  # person id or None
    authors: list                   # [(value, person id or None, shared lines)],
                                    # the primary author first; [] if no one
    for_others: bool                # counted in for_others, for the committer
    mentions: list                  # [(tag, person id)] counted in mentions


@dataclasses.dataclass
class Commits:
    authors: dict = dataclasses.field(default_factory=lambda: counts('lines', 'commits'))
    shared: dict = dataclasses.field(default_factory=lambda: counts('lines', 'commits'))
    for_others: dict = dataclasses.field(default_factory=lambda: counts('lines', 'commits'))
    mentions: dict = dataclasses.field(default_factory=lambda: collections.defaultdict(
        lambda: collections.defaultdict(lambda: {'mentions': 0, 'tags': {}})))
    spans: dict = dataclasses.field(default_factory=dict)
    committed: dict = dataclasses.field(default_factory=dict)
    credits: dict = dataclasses.field(default_factory=dict)


def commits(data, p):
    """The commit figures, as a Commits."""
    f = Commits()
    mention_keys = {commitdata.tag_key(t): t for t in MENTION_TAGS}
    for c in data.commits.values():
        committer, _ = p.resolve(people.clean_name(c.git_author))
        primary = p.primary_author(c)
        author = primary[1] if primary else None
        lines = data.credited_lines(c, reverts_until=datetime.date(c.year, 12, 31))
        a = f.authors[c.year][author]
        a['lines'] += lines
        a['commits'] += 1
        # As in top_opp_committers, a commit whose committer or primary
        # author can't be identified isn't counted as for someone else.
        for_others = bool(committer and author and committer != author)
        if for_others:
            o = f.for_others[c.year][committer]
            o['lines'] += lines
            o['commits'] += 1
        weighted = weighted_authors(p, c)
        split = shares(lines, [w for _, _, w in weighted]) if weighted else []
        if weighted:
            for (_, pid, _), n in zip(weighted, split):
                f.shared[c.year][pid]['lines'] += n
            for pid in {pid for _, pid, _ in weighted}:
                f.shared[c.year][pid]['commits'] += 1
        else:
            f.shared[c.year][None]['lines'] += lines
            f.shared[c.year][None]['commits'] += 1
        mentioned = []
        for t, v in c.tags:
            tag = mention_keys.get(commitdata.tag_key(t))
            pid = tag and p.resolve_value(v)[0]
            if pid:
                m = f.mentions[c.year][pid]
                m['mentions'] += 1
                m['tags'][tag] = m['tags'].get(tag, 0) + 1
                mentioned.append((tag, pid))
        f.credits[c.hash] = Credit(c, lines, committer,
                                   [(v, pid, n) for (v, pid, _), n in zip(weighted, split)],
                                   for_others, mentioned)
        if committer:
            first, _ = f.committed.get(committer, (c, c))
            f.committed[committer] = (first, c)
        first, last, n = f.spans.get(c.year, (c, c, 0))
        f.spans[c.year] = (first, c, n + 1)
    return f


def senders(path, p, root):
    """
    (count, {person id or None: {'messages'}}) for a year of a list's mail.
    As in top_senders, messages from what isn't a person, such as the web
    forms, aren't counted.
    """
    found = collections.defaultdict(lambda: {'messages': 0})
    n = 0
    for _, (_, _, from_name, address) in commitdata.read_tsv(path, people.MAIL_COLUMNS, root):
        pid, status = p.resolve(people.clean_name(from_name), address)
        if status != 'nobody':
            found[pid]['messages'] += 1
            n += 1
    return n, found
