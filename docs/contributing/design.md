# How pages behave

How the control plane's pages look and behave, so that a new one feels like the rest. It is in `control/static/`: `index.html`, `control.js` and
`control.css`. Read this before you add or change anything that people see.

## The look

Colors, fonts, sizes, parts and words are in the [design system](../design-system.md). Read it too.

## Guided flows

**If setting something up takes more than one step, make it a guided flow: one question at a time, like New monkey.** Do not put the steps below each
other on one long page.

### When to use one

| What people do | Use |
|---|---|
| Set up something new, with two or more decisions, or where one answer changes what is asked next | A guided flow |
| Set up something new, with a few fields that belong to one question, such as an API token | One short form |
| Fill in a single field, such as the name of a group | A small window, `small()` |
| Change something that exists | Its page, with a tab for each part if there is more than one. Never the flow again |

First see whether good defaults can take away the extra steps. A flow makes several questions easy to answer. It is no reason to ask more of them.

### How it behaves

1. **One question on each step**, as its heading, in plain words: "Where are its documents?", not "Datasource configuration". A line with the class
   `what` below it says what the answer is for.
2. **The steps are shown at the top**, numbered and with short names. People can go back to any earlier step, but not skip ahead.
3. **Back and Next are at the bottom.** Next checks only this step, and says beside the field what is wrong. Going back keeps every answer.
4. **Each step has a good answer already chosen** where there is one, and says what to keep if someone is not sure.
5. **Say where an answer is found.** If people have to get something elsewhere, such as a key, the step says what to press there, links to the page, and has the field right below.
   See `steps` in `search_monkey_connectors/services.py`.
   A key is checked as soon as it is pasted, and what is wrong is said right below it, as in **Add a provider**. The button can be pressed meanwhile: it waits for the check.
6. **Only what is needed is asked.** The rest has a usual value, behind "Show the other settings" in the last step.
7. **The last step sums up the answers**, each with a Change button that leads back to it. Its main button says what happens, such as "Create monkey",
   not "Finish".
8. **Nothing is saved before that button.** Leaving earlier asks first, and leaves nothing half made. If a connection has to be tested, that button
   saves and tests it. If the test fails, the page of the new thing opens and says why, with everything that was typed still there. **Add a store** tests before it
   saves, which is better where the server can do it: the step where people filled something in says what is wrong, and the last step shows what was found instead of a summary.
   **Add a provider** checks the key in the same way, and has nothing to sum up, so its last step (`then`) says that it works, and what it was set up with.
9. **It ends where people go on**: a new monkey opens at its documents, ready for the first upload.

Aim for two to four steps. If there are more, look for a default that saves one.

### The guide for the first launch

While no AI was set up and there is no monkey, administrators get a guide without a menu, `#welcome`. It is there so that nobody faces empty lists.

- `setup` in `/api/me` decides. A server lists an Ollama from its first start, so that one counts only once it has answered a test question, or a monkey uses it.
- It uses the same page as **Add a provider** (`view().guide`), so a change there reaches both.
- The same steps are on **Monkeys** until there is one, and under **Getting started** in the menu, which Amila asked for in January 2027.
- **No company is favored**: companies are in the order of their names, here and in **Add a provider**. Amila asked for that in January 2027.

### How to build one

`guided()` in `control.js` does all of this for a form. New monkey, model providers, document stores, sign-in services and access use it, so a change
there reaches every flow. For a new one:

1. `index.html`: a form with `novalidate` and a panel for each question, and a last panel for the summary. With `NAME` as a name of your own, it needs
   `NAME-problem`, `NAME-steps`, `NAME-chosen`, `NAME-moves`, `NAME-back` and `NAME-next`, and `NAME-more` if there are other settings to show.
   Copy these from `agent-form`, where NAME is `form`.
2. `control.js`: call `guided()` with the steps, the lines of the summary and what the last button says. Its comment explains each part.
3. Call `start(true)` when the form opens for something new, and `start(false)` for a change. When the form is sent, go on only if `done()` says so, and
   save inside `run()`.

### The exceptions: the canvases of a connector and of a job

A connector is drawn on a canvas: steps from a library, and lines between them. Amila chose it over a guided flow in December 2026, since people must be able to
draw flows of many steps and see how documents travel. Do not take it as a pattern for other forms. It stays simple because:

1. A start and a storage are there from the beginning. Only the place to get documents from is missing.
2. A click does the same as dragging, for phones and keyboards. The step lands where it most likely belongs, with its lines. **Goes on to** draws lines without a mouse.
3. One line says what to do next, until **Start collecting** can be pressed.
4. **Say what you want** has a model draw or change the flow, as a draft to check. See [The chat that draws for you](#the-chat-that-draws-for-you).
5. The steps to add are buttons above the canvas. The settings of the box that was clicked are in a panel beside it.
6. Each step works as it is or asks for one thing. Names of files and what happens when they collide have a usual setting.
7. A line can only be drawn to a step that it may lead to, and never in a circle.

`flow.js` draws and moves steps and knows nothing of what they do. `STEPS` in `control.js` says that. It is our own, since a library (JointJS was looked at) would add
half a megabyte, draw steps that are not real buttons, and still leave the arranging to us.

A job is drawn on the same canvas (`control/static/flow.js`, used by both pages): what people give and the steps, joined to what each step reads. Amila chose it in December 2026.
Its page is laid out like a connector's, which Amila chose in January 2027: a list with **New job**, then the name and **Save** on top, the buttons for boxes above the
canvas, what to do next under it, and the settings of a box and then the chat beside it. A change to one of the two pages goes to the other too. The styles they
share are in `server/static/style.css`.

## The chat that draws for you

Where a model can draw or write something from words, such as the flow of a connector or a job, the chat for it looks and sits the same everywhere. Amila chose this
in January 2027, because the chat was easy to miss.

- It is in the column on the right of what it draws, **last**, below every other box there.
- It is a panel of its own with the classes `panel chatbar`: framed and tinted in the accent colour. No other panel looks like that.
- Its heading begins **Say what you want**. One line under it says what the model reads, and that the person checks the result.
- A large text box with an example as its placeholder, then **Send** as a plain button, and **Undo** once something changed.
- It is an offer and never the only way.

## While people wait

**Whenever someone presses something and Search Monkey works on it, they see what is going on, and cannot press anything that should wait.** Nobody should have to
guess whether a press counted, or go on with something that is not ready. Amila chose the small window in December 2026, over a button that says it all and a bar across the top.

| How long it takes | What people see | How to build it |
|---|---|---|
| A few seconds, such as Stop or Save | The button says it, such as *Stopping…*, with a turning ring. Its form, or the buttons beside it, wait. The rest of the page can be used | `attempt(problem, work)`. A button that is new gets its words in `DOING` |
| Up to a few minutes, such as connecting, testing or uploading | A small window over the page. Nothing else can be pressed, the menu included | `attempt(problem, work, about)`, or `waitFor(about, work)` where the errors are shown in another way |
| Many minutes or longer, such as learning or collecting | Nothing is locked. The thing itself says how far it is, and that people can leave the page. [A notice](#when-it-is-done-and-people-are-elsewhere) tells them when it is done | A state beside its name and a `progress` with the class `far`, as in `drawLearning()` |

The window:

1. **Its title says what is happening, with the name of the thing**: "Connecting to SharePoint", not "Please wait". The text says what for, and how long it can take. It counts the seconds, so that people see it is alive.
2. **Several steps are listed and ticked off** (`steps` and `at`), and what can be counted has a bar (`far`). Show only steps that the page really knows about. Never make up progress.
3. **There is a way out wherever one is possible.** If nothing is saved yet, it is **Stop** (`stop`), which drops the result and keeps what was typed. If all is saved, it is
   **Go on without waiting** (`leave`), and the page says how it went once that is known. Between the two, such as while saving, there is no button.
4. **It does not flash.** The page is locked at once, but the window is seen only after half a second. Work without an `about` gets a window by itself if it takes longer than two seconds.
5. **When it ends, people see how it went**: the next page or step, or beside the button what went wrong, with everything they typed still there.

### When it is done and people are elsewhere

Work that people may leave tells them when it is done: a small notice at the bottom right, on whatever page they are by then, with a button that leads back.
`notify.js` in `server/static/` does this for the control plane's page and the agent's alike. Amila asked for it in January 2027.

- **Only for what this person started**, in this browser. What runs by itself, such as a nightly test, says nothing here. [Alerts](../use/limits.md) are for that.
- **Not for what they see already.** On the page where the work goes on there is no notice, and one that is open goes away when they get there.
- **It stays until they follow or close it**, also on the next page or after the browser was closed. Nobody has to be quick.
- Its title is what happened, with the name of the thing: "Our policies has learned its documents". The line below says what it means for them. The edge is green, or red if something went wrong.
- It has no gold button, since it is not what people came to the page for.
- It never holds text from documents, a question or an answer, since it is kept in the browser.

For new work that takes long: add what it is to `KINDS` in `notify.js`, with where it says how far it is, and what to tell when it is done. Where people start it, call
`notify.expect()` after the API took it. If the page itself waits for the work, call `notify.tell()` when people went on without waiting.

Rules for the code:

- Every press that calls the API goes through `attempt()` or `waitFor()`. Do not turn buttons off and on by hand, and do not write "Loading…" beside them.
- Ask with `confirmed()` before the work, not inside it.
- In a guided flow, `tries` needs `tells`: what the window says meanwhile. `run()` takes the `about` of the window, and gives `tell()` to change it.
- Try it with a slow answer, and press twice.

## When something goes wrong

**Whatever fails, people see it, where they were looking for the result, in plain words.** Amila chose this in January 2027, over a bar on every page and a window. It holds for
every cause: a model service, a store, an add-on or our own mistake.

| What happened | What people see | How to build it |
|---|---|---|
| Nothing came of it | A red box in place of the result | `problemBox("bad", …)` in `app.js` |
| There is a result, but something was missing for it | A yellow box beside the result, which says what | `problemBox("warn", …)` |
| It is being tried again | A blue box that says so, and that there is nothing to do | `problemBox("plain", …)` |
| It was put right by itself | Nothing beside the result. It is listed under **What the monkey did**, whose name says how many problems there were | `trouble.tell()` |
| A whole page or form is affected | A red line above it | The class `alert` |

1. **The title says what happened and to which thing**: "Gemini did not accept the key", not "Error 400". The line below says what to do.
2. **One button puts it right**, in gold, such as **Change the key**. Only people who may do that get it. The others read that it is not their fault and who can help, and can copy a message.
3. **What the service itself said is folded away** under **Details**. It is never the first thing people read, and never has a key in it.
4. **Nothing is typed again.** What people asked or filled in stays, with **Ask again** or the like.
5. **Never go on in silence with less.** If something fails and the work goes on without it, tell it with `matters`.

The words for model services are in `KINDS` in `trouble.py`, and a new kind of failure gets its words there. What was not foreseen still gets a plain sentence.

## The menu

One list under headings: **Use**, **Documents**, **People** and **Administration**. Amila chose it in December 2026 over a short menu with a settings page, so that every page stays in sight.

The menu is for running Search Monkey and for what monkeys share. **Everything about one monkey is in that monkey's page**, with a menu of its own
that the control plane's page and the agent's both draw from `server/static/menu.js`. Amila chose in January 2027 that **the menu is the summary**:

- Its **Home** lists the sections of the menu, in the same order and with the same names, each with how it is now and what needs a look. `NOW` in `control.js` has these lines. A section that is in one is in the other.
- A line leads to its section. That is the only place where the thing is seen **and** changed. There is no **Change** on the home, and no panel at the side.
- Each section begins with the same summary, in a tinted panel (class `now`), with the one thing most people come to do there, if there is one.
- What people would look for in one place is one section: **Documents** has the files, the uploads and the places they come from.

For the menu of Search Monkey and that of a monkey:

- A new page goes under the heading that says what people come to do. What only administrators set up goes under **Administration**, with `data-role="admin"`.
- An item is named for what people do or have, in their words: **Connect AI tools**, not *API tokens*.
- The menu of a monkey is the same on all its pages. Only **Monitor and improve** opens, to show its parts, while it or one of them is open.
- A heading is hidden by itself for people who see nothing below it.
- At its end, in the bottom corner, are who is signed in and which version this is, with **Check for updates** for administrators.
  On one's own computer a newer version is told in a window of its own, in a playful tone, with the button to get it. It opens by itself once for each version, and never over something that people are doing. Amila asked for it in January 2027, since a bar at the top of the page was missed.
  On a server there is neither window nor bar, only a line and **How to update** below the button: whoever runs it plans its updates.

## On every page

- Each page, section and form [says what it is for](rules.md#words).
- What people come to do with a thing, such as **Edit**, is a button beside it on its page. Do not leave it only inside a tab.
  Show it only to those whose role allows it. A name that opens something looks like a link.
- Beside **Save** it says how things are: *Not saved yet*, *Saving…*, or *Saved. Testing…*. What is saved already never holds people up while it is being tested: the window then has **Go on without waiting**. See [While people wait](#while-people-wait).
- Tabs look like the tabs of folders: each has a box, and the open one joins the page below. Amila chose this in December 2026, since words with a line
  under them did not look clickable. Give the `nav` the class `tabs`, in `style.css`, for the control plane and the agent's own pages alike.
- A list is only a list. [Adding a screen](recipes.md#add-a-screen-to-the-control-plane) has the parts that a list and a page are made of.
