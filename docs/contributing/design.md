# Design system

How the control plane's pages look and behave, so that a new one feels like the rest. It is in `control/static/`: `index.html`, `control.js` and
`control.css`. Read this before you add or change anything that people see.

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
5. **Only what is needed is asked.** The rest has a usual value, behind "Show the other settings" in the last step.
6. **The last step sums up the answers**, each with a Change button that leads back to it. Its main button says what happens, such as "Create monkey",
   not "Finish".
7. **Nothing is saved before that button.** Leaving earlier asks first, and leaves nothing half made. If a connection has to be tested, test it in the
   step that asks for it.
8. **It ends where people go on**: a new monkey opens at its documents, ready for the first upload.

Aim for two to four steps. If there are more, look for a default that saves one.

### The example to follow

New monkey, `#agent-form` in `index.html`. In `control.js`, `STEPS` names the steps and their panels, `showPart` and `goToStep` move between them,
`allRight` checks one step, and `drawChosen` draws the summary. `EDIT_TABS` holds the tabs for changing a monkey later. The class `steps` in
`control.css` is the row at the top. These functions work for that form only: when a second flow needs them, share them instead of copying them.

Adding a model provider, a document store, a sign-in service or access does not follow this yet: all their steps are on one page. Do not copy them.

## On every page

- Each page, section and form [says what it is for](rules.md#words).
- A list is only a list. [Adding a screen](recipes.md#add-a-screen-to-the-control-plane) has the parts that a list and a page are made of.
