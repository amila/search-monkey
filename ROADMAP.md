# Roadmap

What comes next for Search Monkey. None of it is built yet. The pages in `docs/` describe only what exists, which is why this file is not among them.

## Where this is going

Someone who knows their documents, and nothing about retrieval, should be able to:

1. **bring in what they have**: files, a website, things that are published every week;
2. **get a good agent from it**, whichever way of searching suits those documents;
3. **have it tuned and kept good**, by the system and not by a data scientist.

Every phase is held to one test: *does a person have to understand a retrieval setting to get a good result?* If so, it is not finished.
For phase 1 the test is: *does a person have to open Keycloak to give someone an account?*

## The order

| Phase | What people get | Size | Needs |
|---|---|---|---|
| [1. Accounts built in](#phase-1-accounts-built-in) | Sign-in that works from the start, and people managed in Search Monkey | L | – |
| [2. Clean start](#phase-2-clean-start) | A fresh baseline, and the cheap fixes to search | S | – |
| [3. Questions without the work](#phase-3-questions-without-the-work) | The system drafts the check questions; people approve them | M | 2 |
| [4. Search by meaning](#phase-4-search-by-meaning) | A second kind of agent, with embeddings and a vector index | L | 2; 3 to judge it |
| [5. The tuner](#phase-5-the-tuner) | An agent that improves the others, with proof | L | 3, 4 |
| [6. Collectors](#phase-6-collectors) | Websites and downloads as sources, kept up to date | L | 2 |

Phase 1 comes first: Search Monkey is made for several people, and today each install needs a sign-in service that someone sets up elsewhere.

Phase 3 comes before embeddings because both the embeddings and the tuner need something to be judged by. Today someone has to write the check
questions by hand, and that is the data scientist's job we want to remove.

Phase 6 depends on none of 3 to 5, but better answers come first. This order was decided on 2026-12-27.

## Phase 1: Accounts built in

`./monkey up` brings its own sign-in service, and administrators look after people in Search Monkey. Keycloak does the security work in the
background. Its connections to other services let people sign in with their company's Microsoft or Google account.

| Step | What people can do |
|---|---|
| **1a. Bundled sign-in** | Install on Kubernetes at an https address, and have accounts at once. Keycloak and its Postgres database come along |
| **1b. Backup and restore** | Save and bring back the accounts, and the control plane's database and key, for which Kubernetes has no script yet |
| **1c. Move from another Keycloak** | Change from Cloud-IAM or the like, keeping user names, so that access and API tokens stay |
| **1d. People page** | Manage people and groups in Search Monkey, beside *Access* |
| **1e. Microsoft, Google and others** | Connect a company's accounts with a short form: ID, secret, and the return address to copy |
| **1f. The same with Docker** | Get all of this from `./monkey up` on one machine |

**How it is installed**

- On by default for a new install with an https `--url`. Without one, the one-time link of `./monkey sign-in` stays the way in: a tunnel to `localhost`
  is an address that the control plane itself cannot use to reach Keycloak.
- Opt out with `--oidc-issuer`, for a service that people have, or with a new option for links and API tokens only. An install that exists
  keeps the sign-in it has until someone asks to change it.
- Keycloak is at the same address, under `/keycloak`, so it needs no name or certificate of its own. The control plane learns to trust an install's own
  certificate, for sign-in only.
- Both run in a namespace of their own. Only Keycloak reaches Postgres, and agents reach neither. The network sees the sign-in pages, not Keycloak's admin console.
- `up` makes the passwords once and never replaces them. `status`, `down` and `uninstall` cover the new parts too.

**The People page**

- Add someone, with a role, groups, and a temporary password that is shown once. Change these, or reset a password or two-step verification.
- Block or remove someone with one button, which also ends their sessions and revokes their API tokens. Today the tokens carry on until they expire.
- Create, rename and delete groups. *Access* follows a new name.
- Passwords are typed only on Keycloak's page, styled like Search Monkey. Rare settings stay in Keycloak's admin console.
- With a sign-in service from elsewhere, the page is hidden, and people are managed there.

**Watch out for**

- Search Monkey gets a credential that can manage accounts. It is limited to this one realm, only administrators who signed in with a browser can use it, and every
  change is in the audit log.
- Access goes with the user name. With several services, nobody may choose their name, and accounts are never joined just because the email matches.
- Someone blocked at Microsoft can stay signed in here until their Keycloak session ends, so those sessions must be short.
- Keycloak and Postgres need about 2.5 GB of memory at most, as well as updates. That is a lot for a small server.

**Done when** someone installs Search Monkey on a cluster, adds a colleague who signs in and asks a question, connects Microsoft sign-in, and
blocks someone at once, all without opening Keycloak.

## Phase 2: Clean start

- Run all 164 questions on the present version. The last full run predates aligned tables, exact search and picture reading, so there is no
  number to compare embeddings with.
- Try the cheap fixes from [why search misses pages](docs/how/search-analysis.md#what-to-try), one at a time: fall back to "any word" when nothing is
  found, label filings with company and period, show more of a page in results. Otherwise embeddings get credit for what a small change would have fixed.

**Done when** the results page has a full run of the present version.

## Phase 3: Questions without the work

An agent gets a trustworthy set of check questions from its own documents, in minutes of a person's time.

- **Draft questions.** A model reads a spread of pages and writes a question, the expected answer and its page. Some span two documents, and some have
  no answer in them.
- **Approve, do not write.** The page shows each draft beside its source page: *Good*, *Fix* or *Drop*. Questions that users really asked are offered first.
- **Score the search by itself.** For each question: was the right page found, and at what rank? This needs no answer from a model once the searches
  are recorded, so it is cheap enough to try many settings.
- **Hold some back.** A fixed part of the questions is never shown to the tuner. It only confirms the final result.

**Watch out for:** drafted questions borrow the page's own words, which flatters keyword search. They must be reworded the way a person would ask, and
the page should show how many of them came from real users.

**Done when** someone who has never seen the project gets 40 approved questions for a new folder in under 20 minutes, and scores on drafted questions
rank two known setups the same way as the hand-written ones do.

## Phase 4: Search by meaning

When creating a monkey, people choose how it searches:

| Kind | Finds | Good for |
|---|---|---|
| **By words** | What we have today, with Tantivy | Codes, names, figures, exact terms |
| **By meaning** | Pages that say the same in other words, with embeddings | Questions in everyday language, policies, manuals |
| **Both** | The two rankings merged | When unsure |

All three keep what makes the answers trustworthy: the model still searches, reads whole pages and cites them, and the citation check stays. Only the
`search` tool changes.

**What to expect.** Of 27 misses we analysed, 7 were pages that used other words than the question and 3 were searches that needed every word. Embeddings
aim at those 10. Another 9 were the wrong filing, where near-identical reports may confuse embeddings just as much.

**What to build**

- A search interface with three implementations. Tantivy stays in every agent, because it also holds the page text, the catalogue and the file records.
- Pages cut into overlapping pieces for embedding. A match leads back to its page, so citations do not change.
- Embedding calls in `llm.py`, and in the gateway, which today lets agents call chat paths only. They count towards the daily limit.
- The embedding model as a choice of its own. Anthropic offers none, so an agent that answers with Claude needs a second provider. Ollama is the default, to keep
  documents on the machine.
- Vectors in the agent's own workspace, which can be deleted and made again like the index. Changing the embedding model builds a new set beside
  the old one, then swaps.
- Access applied **before** ranking, as now. Someone's result must never depend on documents they may not see.

**Which vector database.** One that runs inside the agent, not a server. Agents reach only the control plane, and a shared server would put
every agent's documents in one place. Try `sqlite-vec` first (one file, exact search) and LanceDB second. The FinanceBench set would be about 36,000 vectors
at three pieces a page, which should not need more. Test speed, and memory within the 1 GB that an agent gets by default. Either is a new dependency, so it
needs a yes first.

**Done when** all three kinds have run on FinanceBench and on a new invented set, the results are published whichever way they go, and the access tests pass for
each kind. Words stays the default unless the numbers say otherwise. The README and docs, which now say "without embeddings", are changed to match.

## Phase 5: The tuner

An agent that does what a data scientist would: looks at what went wrong, forms an idea, tries it, and keeps it only if it helps. It works for every kind
of agent, including today's.

**What people see:** a *Tune this monkey* button, a limit on what it may spend, and then a card such as:

> Search by both, with smaller pieces: 31 → 36 of 40 right. Two questions got worse. Costs 8% more per question. **Apply** · See details

**How it works**

1. **Diagnose.** Sort the wrong answers by cause: page not found, found but not opened, read but misunderstood, or a bad check question.
2. **Propose.** A model picks the next thing to try from a fixed list of settings, given those causes. It cannot write code or invent settings.
3. **Screen cheaply.** Run the recorded searches again under each candidate, and compare how often the right page is found. Most candidates end here.
4. **Confirm.** The best few answer the questions in full, as trials do now.
5. **Prove.** The winner runs on the questions held back. Code decides whether it won, not the model that proposed it.
6. **Apply.** One click, and one click to go back.

| What it may change | Cost to try |
|---|---|
| Number of results, how words and meaning are weighed, fallback, extra keywords, length of excerpts | Low: search only |
| Instructions, answering model | Medium: answers needed |
| Size and overlap of pieces, embedding model, picture reading | High: documents are indexed again, beside the live index |

**What we already have:** checks on a schedule, trials that leave the live agent alone, recorded searches, comparison with a test for chance, and token limits.
Trials now cover only the model and the prompt, so they need to cover search settings and a second index.

**Rules for it**

- It never edits the questions or expected answers. It may flag one as wrong for a person to look at.
- Users' questions go first, and it stops at its spending limit.
- "No improvement found" is a normal result, and is said plainly.
- Applying by itself comes later, as an option, and only after proposals have proved reliable.

**Then keep it good:** when health drops or many documents change, the tuner offers to run again.

**Done when** starting from default settings, on two sets it has not seen, it gets a gain on the held-back questions that is unlikely to be chance, without
anyone touching a setting.

## Phase 6: Collectors

People describe where data is, and it arrives and stays current. A **collector** fetches; an agent reads what it fetched. Several agents can use one
collector, chosen as a datasource like a bucket is today.

**The boundary.** Agents have no internet, and that must stay so. A collector is a separate container with the opposite rights: it reaches the sites it is
allowed to, and has no access to agents' documents, model keys or the control plane's data. The launcher starts it, for Docker and Kubernetes.

Build it in steps, each useful by itself:

| Step | What people can do |
|---|---|
| **6a. More formats** | Use web pages, Word, Markdown and text files, not only PDF. A citation leads to the web address and heading where there are no pages |
| **6b. Download on a schedule** | Give a list of links, a feed or a sitemap. New and changed files are fetched, unchanged ones are not |
| **6c. Websites** | Give an address and how far to follow links. Pages that need a browser to load are supported |
| **6d. Describe it in words** | "Get the council's meeting minutes every Monday." A model drafts the collector and shows ten results. The person approves before it runs |
| **6e. Sites with a sign-in** | An administrator stores a login, encrypted. Only that collector can use it |
| **6f. Your own code** | An administrator runs a container that writes files to a folder. For everything else |

**Rules for it**

- Each collector has a list of allowed sites. Private and internal addresses are refused, redirects included.
- It respects `robots.txt`, limits its speed, and has a ceiling on files and size. The person who sets it up is told that they need the right to use the content.
- If a site is down or suddenly almost empty, the last good copy stays and someone is alerted.
- Each file keeps its address and the time it was fetched, and answers show them.
- Web content is untrusted. In 6d the model fills in a form that code checks; it does not write a program.

**Done when** someone without programming experience turns a public website into an agent that cites it, and sees next week's changes in its answers without
doing anything.

## Not now

- **Questions that need calculation over tables**, such as totals from a spreadsheet or database. Search cannot answer these reliably; they need a query tool, which
  is a project of its own.
- **Training or fine-tuning models.** The tuner chooses settings only.
- **One shared vector database for all agents.** It is worth another look only if single agents outgrow what runs inside them.

## Decisions needed

| Decision | Recommendation | Needed before |
|---|---|---|
| Bundled sign-in with Docker too? | Yes, after Kubernetes works, so that both installs stay alike | Step 1f |
| Elasticsearch itself, or keep Tantivy? | Keep Tantivy. It ranks by keyword relevance as Elasticsearch does, without a server to run. Search an existing Elasticsearch later, if a user has one | Phase 4 |
| Is *Both* a kind of its own? | Yes. It costs little once the other two exist, and suits people who do not know which to choose | Phase 4 |
| Does the tuner apply changes by itself? | No. It proposes and a person clicks | Phase 5 |
| Who may create collectors? | Operators, for sites an administrator allowed. Logins and own code: administrators only | Phase 6 |
