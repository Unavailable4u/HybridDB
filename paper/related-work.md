# Related work

**Read each work fully before citing it.** None has been read in full yet.
"Parts" means selected sections were seen through search and summary tools. "No" means only a title, abstract or
summary. Check every statement below against the source.

## The closest work: the index loop

| Work | Tries a change before it is used | Checks afterwards and can undo | Seen |
|---|---|---|---|
| [Das et al., Azure SQL auto-indexing, SIGMOD 2019](https://15799.courses.cs.cmu.edu/spring2022/papers/23-systems5/das-sigmod2019.pdf) | Uses database copies for experiments | Yes: statistical test on before and after figures, automatic revert | Parts |
| [Chakkappen et al., Oracle Automatic Indexing, PVLDB 2025](https://www.vldb.org/pvldb/vol18/p4924-chakkappen.pdf) | Yes, on production with the index hidden; no copy | Keeps earlier plans for queries that got slower | Parts |
| [Yadav et al., AIM, ICDE 2023](https://arxiv.org/abs/2605.31406) | Yes, on a copy with replayed production traffic | Yes: a detector flags indexes that cause regressions | Parts |

All three weigh or catch the cost to writes, and all three work on indexes, not on the shape of tables.

**Checked 2026-12-30, through a summary tool, not a full reading:** none of the three was found to report how many
bad indexes each of its checks catches or misses, or to compare the system with a check removed. Azure gives one
figure for all reverts together. This must be confirmed by reading them.

- Azure reports that about 11% of its automated actions were reverted (figure from 2018).
- Azure already names our `reads_pause` problem: a query that runs rarely, such as a weekly report, can be
  missed when an index is dropped. It uses a usage window of about 60 days.

## What this means for HybridDB

HybridDB's index loop is **not new**, and in two places it is weaker than the work above:

- its copy is tested with single statements and a sample of logged values (or guessed ones), not with replayed
  traffic, which AIM does;
- its live check compares average times over seconds, with no statistical test.

It differs in being a small open PostgreSQL container with the agent inside it, which is useful engineering but
not by itself a research result.

## Estimates against measured time

That the planner's estimate can keep an index that makes queries slower is well known; our planner figures are
no finding of their own.

| Work | Why it matters here | Seen |
|---|---|---|
| Ding et al., AI Meets AI, SIGMOD 2019 | Learns from executions to avoid index regressions | No |
| [Siddiqui and Wu, index tuning overview, arXiv 2308.13641](https://arxiv.org/abs/2308.13641) | Surveys regressions and verifying as tuning goes | Parts |

## Tools

| Work | What it does | Seen |
|---|---|---|
| [pgroll](https://github.com/xataio/pgroll) | Keeps old and new schema versions usable during a migration, with rollback; a person writes the migration | Parts |
| [DBLab Engine](https://github.com/postgres-ai/database-lab-engine) | Fast copies of PostgreSQL to test indexes and migrations | Parts |
| [Dexter](https://github.com/ankane/dexter) | Finds and can create PostgreSQL indexes | Parts |

## Agents, schema change and evaluation

| Work | Why it matters here | Seen |
|---|---|---|
| [CoRE, arXiv 2612.23517](https://arxiv.org/abs/2612.23517) | An agent decides how a new table joins an existing schema; the abstract does not mention moving live data | No |
| [Living Databases, arXiv 2605.00676](https://arxiv.org/abs/2605.00676) | A model for schema change and versions | No |
| [DBA-Bench, arXiv 2607.22165](https://arxiv.org/abs/2607.22165) | Tests agents on live databases with safety limits | No |
| [Kaya et al., arXiv 2611.30483](https://arxiv.org/abs/2611.30483) | What limits damage from agent mistakes | No |
| [Chen et al., DBAgent, PVLDB 2026](https://www.vldb.org/pvldb/vol19/p3928-chen.pdf) | Model-based agent for operations and maintenance | No |
| [IDSTune, arXiv 2607.22031](https://arxiv.org/abs/2607.22031) | Several agents tune, with checks before applying | No |
| [Pavlo et al., PVLDB 2021](https://par.nsf.gov/servlets/purl/10312181) | Self-driving database (NoisePage) | No |
| [TINE, vendor summary](https://www.pingcap.com/blog/database-branching-ai-agents-tine/) | A database branch for each schema change | No |
| [Tibbetts, Ballast, preprint 2026](https://bulrushlabs.com/papers/ballast-preprint-2026-10.pdf) | A model reviews migrations before they run | No |

## Still to search

Workload-driven schema redesign, online schema migration (lazy and staged), and showing that two schemas give
the same answers. These matter most if the paper is about reshaping.
