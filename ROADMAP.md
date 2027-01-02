# Roadmap

What comes next for Search Monkey. Phases 1 and 7 are built, phases 3 to 6 in part, and phase 2 is not. Some things were [built beside the phases](#built-beside-the-phases). The pages in `docs/` describe only what exists, which is why this file is not among them.

## Where this is going

Search Monkey is a knowledge platform that lets anyone build a knowledge agent from their own documents in a few clicks. Someone who knows
their documents, and nothing about retrieval, should be able to:

1. **bring in what they have**: files, a website, things that are published every week;
2. **get a good agent from it**, whichever way of searching suits those documents;
3. **have it tuned and kept good**, by the system and not by hand.

Every phase is held to one test: *does a person have to understand a retrieval setting to get a good result?* If so, it is not finished.
For phase 1 the test is: *does a person have to open Keycloak to give someone an account?*

## The order

| Phase | What people get | Size | Needs |
|---|---|---|---|
| [1. Accounts built in](#phase-1-accounts-built-in) | **Built.** Sign-in that works from the start, and people managed in Search Monkey | L | – |
| [2. Clean start](#phase-2-clean-start) | A fresh baseline, and the cheap fixes to search | S | – |
| [3. Questions without the work](#phase-3-questions-without-the-work) | **Mostly built.** The system drafts the check questions; people approve them | M | 2 |
| [4. Search by meaning](#phase-4-search-by-meaning) | **Built, not yet measured.** A second kind of agent, with embeddings and a vector index | L | 2; 3 to judge it |
| [5. The tuner](#phase-5-the-tuner) | **Mostly built, not yet proven.** An agent that improves the others, with proof | L | 3, 4 |
| [6. Collectors](#phase-6-collectors) | **Mostly built.** Websites, downloads and services as sources, kept up to date | L | 2 |
| [7. Easier screens](#phase-7-easier-screens) | **Built.** Change something on a page of its own, not in a form elsewhere on the screen | M | – |

Phase 1 came first: Search Monkey is made for several people, and each install needed a sign-in service that someone set up elsewhere.

Phase 3 comes before embeddings because both the embeddings and the tuner need something to be judged by. Writing check questions by hand was the
work to remove.

Phase 6 depends on none of 3 to 5, but better answers come first. This order was decided on 2026-12-27.

Phase 7 came before phase 3, since phases 3, 5 and 6 all add screens, which can now follow its pattern. See [decisions needed](#decisions-needed).

## Phase 1: Accounts built in

**Built in December 2026.** [Accounts and sign-in](docs/deploy/sign-in.md) describes it. `./monkey up` brings Keycloak, with Docker and on Kubernetes, and
administrators look after people on a page of Search Monkey.

What was decided on the way:

- Keycloak is part of the system, and the only sign-in service. Others, such as Microsoft's or a company's own, connect to it. An outside service in its place, such
  as Cloud-IAM, is no longer supported.
- People reach Keycloak through the control plane, at `/keycloak` of the same address. So it works at any address, also through a tunnel to `localhost`, and needs no
  certificate of its own. The price is that passwords pass through the control plane, though it does not keep them.
- `--no-accounts` leaves it out, for someone who works alone.

**Still to do:** try Microsoft and Google with real accounts. So far they were tried against a second Keycloak that played a company's service. The groups of a company are read from Microsoft Graph, and were tried against one that is played here.

## Phase 2: Clean start

- Run all 164 questions on the present version. The last full run predates aligned tables, exact search and picture reading, so there is no
  number to compare embeddings with.
- Try the cheap fixes from [why search misses pages](docs/how/search-analysis.md#what-to-try), one at a time: fall back to "any word" when nothing is
  found, label filings with company and period, show more of a page in results. Otherwise embeddings get credit for what a small change would have fixed.

**Done when** the results page has a full run of the present version.

## Phase 3: Questions without the work

**Built in December 2026, but not yet proven.** [Drafting questions](docs/agents/checks.md) describes it. The agent's model drafts check questions from the
documents, and a person chooses *Good*, *Fix* or *Drop* beside the page that proves each answer. Questions that users really asked come first.

What was decided on the way:

- A draft is only shown if its quote is on the page and the model gives the same answer a second time, without being told the first.
- Questions without an answer ask about a time 15 years earlier. Asked to think of something that the documents lack, a 9B model mostly named what is on
  another page: of 8 such questions, at least 2 had an answer, and probably a third.
- A person still has to look. Of 38 drafts by a 9B model on 84 company filings, 2 were plainly wrong and 2 loosely worded: one turned a gain into
  a loss, one left out "thousands". The page warns of figures that are not on the source page, which caught the second.
- Each check now says how often searching found the page with the answer, and how high. The same searches can be done again on another index without a
  model, by `search_score.py`. The tuner is to use that.

**Still to do:**

- **See whether drafted questions can be trusted to judge.** They should rank two known setups the same way as the hand-written ones do. This needs the
  runs of phase 2.
- **Get below 20 minutes**, with a person who has never seen the project. Writing 40 drafts took 23 minutes with the 9B model on a laptop, and deciding can go
  on meanwhile. A hosted model was not tried.

## Phase 4: Search by meaning

**Built in December 2026 and January 2027:** the choice between *By words*, *By meaning* and *Words and meaning* for a new monkey, and a reranker for all three.
[Its page](docs/use/search.md) describes them. An agent by meaning keeps its pages and vectors in LanceDB and has no Tantivy index: about 0.2 seconds a search for 36,000 vectors, within 1 GB. **Still to do:**
the measurements (also of the three ways to cut up pages: passages, whole sentences, whole pages, and one that a model works out), and answering from the old vectors while those of another model are made.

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

- A search interface with three implementations. An agent by words has only Tantivy, and one by meaning only LanceDB. Each also holds the page text, the documents and the file records.
- Pages cut into overlapping pieces for embedding. A match leads back to its page, so citations do not change.
- Embedding calls in `llm.py`, and in the gateway, which today lets agents call chat paths only. They count towards the daily limit.
- The embedding model as a choice of its own. Anthropic offers none, so an agent that answers with Claude needs a second provider. Ollama is the default, to keep
  documents on the machine.
- A reranker as a choice of its own: a second model that re-sorts what was found. Ollama has none, so it is off unless someone chooses it.
- Vectors in the agent's own workspace, which can be deleted and made again like the index. Changing the embedding model builds a new set beside
  the old one, then swaps.
- Access applied **before** ranking, as now. Someone's result must never depend on documents they may not see.

**Which vector database.** One that runs inside the agent, not a server. Agents reach only the control plane, and a shared server would put
every agent's documents in one place. The choice was LanceDB. The FinanceBench set would be about 36,000 vectors at three pieces a page.

**Done when** all three kinds have run on FinanceBench and on a new invented set, the results are published whichever way they go, and the access tests pass for
each kind. Words stays the default unless the numbers say otherwise.

## Phase 5: The tuner

**Built in December 2026 and January 2027:** the settings that only need the recorded searches, and the size of the pieces. [Tuning](docs/agents/checks.md#tuning) describes it.
It is now a part of [Improving](docs/agents/checks.md#improving), which looks again by itself when health drops or documents change. It has not been proven with a real model yet.

What was decided on the way:

- **No model proposes anything yet.** There are few ways to try, and trying them all on recorded searches costs almost nothing.
  A model is needed once there are too many settings to try them all.
- **Half of the questions are held back**, as proof needs at least six answers that change. Each question stays on its side for good.
- **What was applied is kept by the agent itself**, so that *Apply* and *Go back* need no restart, and work the same without a control plane.
- **There is no limit to fill in.** The page says what a tuning takes, and it ends at twice that.

**Still to do:**

- **Run it on real documents and a real model.** Recorded searches cannot tell what the model would have searched for next, so it is not
  known how well more pages found predict more right answers. This needs the runs of phase 2.
- **The other settings** in the table below: how words and meaning are weighed, extra keywords, length of excerpts, instructions, the answering
  model, and what needs a second index, other than the size of the pieces.

The whole plan is an agent that improves the others: it looks at what went wrong, forms an idea, tries it, and keeps it only if it helps. It works for every kind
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

**Then keep it good:** built in January 2027 as [Improving](docs/agents/checks.md#improving), which also tries skills and writes test questions.

**Done when** starting from default settings, on two sets it has not seen, it gets a gain on the held-back questions that is unlikely to be chance, without
anyone touching a setting.

## Phase 6: Collectors

**6a, 6d and most of 6b, 6c and 6e were built in December 2026**, as [connectors](docs/use/connectors.md).

What was decided on the way:

- They are called connectors, and operators may set one up for any public site. Each belongs to whoever made it, who can share it.
- A connector is a flow that people draw on a canvas, or have a model draw from a description. It can start on a schedule, when asked, or when another system calls.
- Services such as SharePoint, Google Drive, SFTP and Slack come from a library, Unstructured Ingest, behind one thin layer. We write none by hand.
- An administrator adds a service once, with its key. Connectors can take a part of it, and an agent can also read all of it directly.
- A step converts documents to Markdown, also scanned ones, in a container without a network.

**Still to do:** try the services with real accounts, as only SFTP, S3 and Azure were tried, with test servers. Then feeds and sitemaps, pages that need a browser, websites
with a sign-in, and SFTP with a key file.

People describe where data is, and it arrives and stays current. A **collector** fetches; an agent reads what it fetched. Several agents can use one
collector, chosen as a datasource like a bucket is today.

**The boundary.** Agents have no internet, and that must stay so. A collector is a separate container with the opposite rights: it reaches the sites it is
allowed to, and has no access to agents' documents, model keys or the control plane's data. The launcher starts it, for Docker and Kubernetes.

Build it in steps, each useful by itself:

| Step | What people can do |
|---|---|
| **6a. More formats** | **Built in December 2026**, with PowerPoint too. Use web pages, Word, Markdown and text files, not only PDF. A citation leads to the web address and heading where there are no pages |
| **6b. Download on a schedule** | **Built for lists of links.** Give a list of links, a feed or a sitemap. New and changed files are fetched, unchanged ones are not |
| **6c. Websites** | **Built, but for pages that need a browser.** Give an address and how far to follow links. Pages that need a browser to load are supported |
| **6d. Describe it in words** | **Built.** "Get the council's meeting minutes every Monday." A model drafts the collector and shows ten results. The person approves before it runs |
| **6e. Sites with a sign-in** | **Built for services, not for websites.** An administrator stores a login, encrypted, and says who may use it |
| **6f. Your own code** | An administrator runs a container that writes files to a folder. For everything else |

**Rules for it**

- Each collector has a list of allowed sites. Private and internal addresses are refused, redirects included.
- It respects `robots.txt`, limits its speed, and has a ceiling on files and size. The person who sets it up is told that they need the right to use the content.
- If a site is down or suddenly almost empty, the last good copy stays and someone is alerted.
- Each file keeps its address and the time it was fetched, and answers show them.
- Web content is untrusted. In 6d the model fills in a form that code checks; it does not write a program.

**Done when** someone without programming experience turns a public website into an agent that cites it, and sees next week's changes in its answers without
doing anything.

## Phase 7: Easier screens

**Built in December 2026**, with tabs for the parts of a page: people, groups and services; what one person is and may ask; the settings of a provider or store and
the monkeys that use it; the check questions and their schedule. Not tried yet: whether someone new changes a person's access without being shown how.

**The problem it solved.** On several screens, *Change* filled in a form somewhere else on the same screen and moved you there. It was easy to miss what happened. The same
form added and changed, so it was not always clear which you were doing. The Back button did not undo it, and a reload lost it.

| Screen | What *Change* did |
|---|---|
| **Access** | Fills the form above the list, and scrolls up |
| **People** | The same for a person. A sign-in service fills a form below its list, and renaming a group uses the box for a new one |
| **Model providers** | Fills the form above, still titled "Add or change a provider", with no Cancel. If you edit the name, you get a second provider |
| **Document stores** | The same, with the form below the list |
| **Alerts** | Has no *Change*. You type the webhook's name again, exactly, to replace it |
| **Check questions**, on a monkey's own page | Opens a form above the list |

Editing a monkey already works better: a page of its own, with an address, *Save* and *Cancel*. The rest should work the same way.

**The pattern, the same everywhere, and for new screens too**

1. **A list is only a list.** Click a row to open it. *Add* is at the top right.
2. **Each thing has its own page and address**, such as `#people/ana`. Back, reload and sending someone the link all work.
3. **Adding and changing look different.** The title says which it is, and a name that cannot change is not a field.
4. ***Save* and *Cancel* stay at the top right.** Leaving with unsaved changes asks first.
5. **After saving, you are back in the list**, with what changed marked and said in words. After an error you stay, with everything you typed.
6. **Only one-field changes use a small window**, such as renaming a group.
7. **What takes something away is apart from the rest**, and says what it does.

### Mockups

These are the drawings with invented people that settled the direction. The screens differ in details, such as more tabs.

**People, just after a save.** Four tabs replace one long page of lists and forms.

![The People list with tabs, a message that ana is now an Operator, and her row marked](assets/roadmap/people.png)

**One person.** Everything about Ana in one place, also what she may ask and why. Built as three tabs.

![A page for Ana Silva with her role and groups, what she may ask, signing in, and block or remove](assets/roadmap/person.png)

**What a group may ask.** It shows what a save would change before you save.

![A page for the group HR with ticks for each monkey's datasources and a summary of the change](assets/roadmap/access.png)

**Adding a model provider.** Choose the kind first, then see only the fields it needs. Saving tests it.

![Three steps: choose where the model runs, give its key, and test](assets/roadmap/provider.png)

**A small change.** One field, so a small window over the list.

![A small window to rename the group HR](assets/roadmap/group.png)

The drawings come from [one page](assets/roadmap/mockups.html) that uses the app's own styles. Open it in a browser with `?people`, `?person`, `?access`, `?provider` or `?group`.

It needed no new dependency, and stays plain HTML, CSS and JavaScript.

**Done when** no button fills in a form elsewhere on the screen, every page above survives Back and reload, all of it works on a phone and by keyboard, and someone
new changes a person's access without being shown how.

## Built beside the phases

These were not planned here, and were built in December 2026 and January 2027:

| What people get | Still to do |
|---|---|
| [Follow-up questions](docs/how/methodology.md#follow-up-questions), as in a conversation | Measure how well models understand them |
| [Monkey's Notes](docs/agents/notes.md), which an agent writes and people correct, also suggested from questions | See whether they help with real documents and models |
| [Skills](docs/agents/skills.md): how-tos drafted from good answers and corrections, approved by a person | See whether they help with real documents and models. Drafts from questions that many people ask, and ready-made skills |
| [Right or wrong](docs/agents/feedback.md) below each answer, for those who run the agent to act on | – |
| [On one's own computer](docs/get-started/this-computer.md), without Docker or accounts, with a guided first start | Sign the Mac and Windows apps, and try the Windows one on people's computers |
| [Company sign-in](docs/deploy/sign-in.md#groups-from-microsoft), with the groups of a company from Microsoft | Try it with a real company. Active Directory without Entra |
| [Jobs](docs/agents/recipes.md): work in several steps, such as checking a contract, drawn by hand or from a description | See how well models do them with real documents |
| [Add-ons](docs/use/add-ons.md), to look things up in Jira, Notion and other services while answering | Try most of them with real accounts |
| [Notices](docs/get-started/first-monkey.md#when-something-takes-a-while) when work that someone started is done | – |
| [A vault](docs/how/security.md#passwords-and-keys) for passwords and keys | Connect a vault that a company has already |

## Not now

- **Questions that need calculation over tables**, such as totals from a spreadsheet or database. Search cannot answer these reliably; they need a query tool, which
  is a project of its own.
- **Training or fine-tuning models.** The tuner chooses settings only.
- **One shared vector database for all agents.** It is worth another look only if single agents outgrow what runs inside them.

## Decisions needed

| Decision | Recommendation | Needed before |
|---|---|---|
| Elasticsearch itself, or keep Tantivy? | Keep Tantivy. It ranks by keyword relevance as Elasticsearch does, without a server to run. Search an existing Elasticsearch later, if a user has one | Phase 4 |
| Does the tuner apply changes by itself? | Only if someone chose **Improve by itself** for that agent. Otherwise it proposes and a person clicks | Phase 5 |
| Who may create connectors? | Operators, as built, for any public site. An administrator could allow each site first, which is safer and one more step. Logins and own code: administrators only, as built for services | 6f |
