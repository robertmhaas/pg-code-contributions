# PostgreSQL code contribution data

Data about who contributes to the PostgreSQL development process. We
extract data from the commit log, and count messages posted to
pgsql-hackers. This data is visualized here:

https://rhaas.dev/projects/contributions/

I do not intend to present the way that this repository categorizes
things as normative or official. I've attempted to build something
that seems reasonable and fair to me, but you're welcome to build
your own thing that works differently, or suggest improvements to this
one. Since all of the data gathered here is public, you can also use
the data to build your own reports that differ from mine in whatever
ways seem useful to you.

I don't currently have plans to try to collect data here on non-code
contributions, or contributions to repositories other than PostgreSQL
itself. It's possible that I may make such plans in the future, or
that someone may submit a pull request to add functionality. Right
now, that's out of scope.

Data before 2016 is currently inaccurate and shouldn't be used. What's
missing is tag extraction for earlier years, which will have to be
done by turning prose credits (like "reviewed by Robert") into real
commit tags (like "Reviewed-by: Robert Haas <robertmhaas@gmail.com>")
via tag overrides.

## Counting Lines

Lines of code are not a great way to judge depth of contribution,
because it's easy to write a lot of code without accomplishing
anything very useful, and it's possible to write very little code and
do something amazing. Nonetheless, I find it better to have some
information about the number of lines that each person changed, so
this repository works that out.

I only count lines inserted. Deleting lines of code is valuable and
sometimes a lot of work, but on the whole I think adding code is a
more interesting metric, so I only count insertions. I do not
distinguish between different types of insertions, so adding actual
C code counts the same as adding documentation or comments or test
case files. This might be something to refine in the future.

Lines are counted using `git log --shortstat -w -M`. `-w` ignores
whitespace-only changes. `-M` detects and discounts renames.

Some commits are marked so that their lines are not counted in the
statistics, or only some of their lines are counted. When a commit is
reverted, neither the lines added by the original commit nor the lines
added by the revert commit are counted. Some commits, like translation
updates, copyright updates, moving code between files, and committing
generated files, are judged to be mechanical commits; their lines are
also not counted. Translation updates are always marked as mechanical,
and other commits are marked as mechanical if they insert at least 300
lines and at least half of the inserted lines appear to be mechanical.
If a commit looks to be partially mechanical, we try to count the lines
for the non-mechanical portions only.

For my blog posts, I only count reverts that happen during the same
year as the original commit. This tends to be a reasonably good rule,
because I don't want to go and update blog posts after the fact, and
also because a lot of what gets reverted tends to be stuff committed
in March or April, and it's usually gone by December of that year.
Reports that are continuously updated can count reverts no matter when
they happen.

## Authorship

The authors of a commit are understood to be the people who are credited
by an `Author` or `Co-authored-by` trailer, either one written in the
actual commit message or one reconstructed from the prose description
therein. If nobody has an `Author` or `Co-authored-by` trailer, then
the committer, meaning whoever is listed as the git `Author`, is taken
to be sole author of the commit. A committer who wishes to receive
partial authorship credit for someone else's patch in these statistics
must list themselves as an author or co-author.

It's impossible to know from looking at a commit message how much work
each person did. Historically, I did the simplest thing possible:
authorship was attributed entirely to the first author or co-author, and
the rest were ignored. That method is still used, but now there's also a
second method, where we attribute each commit to all of the authors (so
the number of author credits is much larger than the number of commits)
and divide the lines among the authors (so that the total number of
lines attributed to all people is the same as in the first-author
method).

When this second method is used, the lines are not divided equally.
Earlier authors get more, and if there are both authors and co-authors,
the authors are weighted more heavily than the co-authors. In a simple
case where two people are credited, and both are authors or both are
co-authors, 2/3 of the lines are attributed to the first author, and
1/3 to the second author; with four authors, the lines would be divided
4/10 to the first author, 3/10 to the second, 2/10 to the third, and
1/10 to the fourth. When there is a mix of authors and co-authors, the
weights assigned to the authors are doubled, so a patch with two
authors followed by a co-author would give 6/11 of the lines to the
first author, 4/11 to the second author, and 1/11 to the third author.
Naturally, this is completely arbitrary, and might be wildly wrong in
any particular case, but we don't have a way to know what is right.

The weighted method doesn't usually produce dramatically different
results than the first-author method. Sometimes it does: there are
some big commits that have multiple authors, and sometimes a certain
person's work in a particular year consists mostly of being involved
in one of those big commits. On the whole, the weighted method tends
to increase the apparent contribution of committers relative to
non-committers, since committers fix up a lot of patches before
pushing them. Whether that's fair or not is in the eye of the beholder.

## People

Identifying people is hard. Generally, they are identified by a name
or an email address or both, but sometimes the same person uses more
than one email address. People are also sometimes known by more than
one name, either because they have an alias, or because they change
their name, or due to typos. `people.txt` records what we think people's
canonical names are, and all of the other names and email addresses
that we have for them.

Some people (but not all of them) are given a `URL-Name` in `people.txt`.
That's a stable name, suitable for inclusion in a URL, that this
repository generates for that person. I don't do this for everyone
because it doesn't seem useful to build a contributor profile for
every person who has ever sent a single email to the list; people
get a `URL-Name` when they meet an activity threshold.

Tools such as Coverity are marked as not being people, and aren't
credited as authors.

## Corrections

Everything in `data` is autogenerated and shouldn't be changed except
by the automated scripts. Where the autogenerated results are inaccurate,
the usual fix is to add something to `overrides`.

When the role someone played in a commit isn't properly recorded, the
solution is to add something to `overrides/tag-fixes/YYYY.tsv`. Each
non-comment line has four tab-separated fields: `hash`, `verb`, `tag` and
`value`. For example:

```
# "Dagfinn Ilmari Mannsåker, reviewed by Shubham Khanna. Some subtractions by me."
0d9937d1185	insert	Author	Dagfinn Ilmari Mannsåker
0d9937d1185	append	Reviewed-by	Shubham Khanna
0d9937d1185	append	Co-authored-by	Robert Haas (subtractions)
```

`insert` says the value should be logically inserted before all existing
entries for the same tag; here, Dagfinn is inserted ahead of any other
authors. `append` adds a value after existing entries for the same tag.
`delete` removes matching entries. `replace` throws away all existing
entries for that tag and inserts the given entries in their place. Don't
combine it with any other verb.

Apart from `Author` and `Co-authored-by`, the tags we use to credit
people are `Reviewed-by`, `Reported-by`, `Tested-by`, `Suggested-by`
and `Diagnosed-by`.

Many older commit messages give credit only in prose, as in "Patch by
Jane Doe, reviewed by John Roe", and some tags are malformed. Tag fixes
turn these into the tags above.

If the automatic logic has made a wrong judgment about whether a certain
commit is a revert, or of which commits it reverted, or of whether it was
mechanical, that can be fixed in `overrides/line-adjustments/YYYY.tsv`.

If the automatic logic has merged two people into a single individual in
`people.txt` or has failed to merge two entries that actually are a single
human being, the fix is to update `people.txt`.

Pull requests are welcome. Run `check-commits.py` and `check-people.py`
first.

## Mail

`extract-mail.py` processes `mbox` files downloaded from `postgresql.org`
and writes the results into `data/mail`. There is nothing to override
here. Once a month is over, `python3 extract-mail.py --append` downloads
it, adds it to the data without rebuilding the whole year, and runs
`update-people.py`.

## Contributors

`fetch-contributors.py` reads the lists of core team members, past and
current major contributors, and past and current significant contributors,
and writes the results to `data/recognized-contributors.tsv`. There is
nothing to override here, either.

## Reporting

To load all the data into a database, do something like this:

```sh
python3 export-db.py -o contributions.sql
createdb contributions
psql -q -f contributions.sql contributions
```

If JSON is more convenient, run `export-json.py`.
