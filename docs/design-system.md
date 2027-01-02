# Design system

How Search Monkey looks and speaks. It keeps every page feeling like one product, and easy for someone who knows their documents and nothing about search,
models or servers. The look is called **Magnifier**: the gold ring, sky blue and brown of the monkey's magnifying glass.

It covers the web page of the control plane, an agent's own pages and the sign-in pages, whose theme is in
[`deploy/keycloak/theme`](https://github.com/amila/search-monkey/tree/main/deploy/keycloak/theme). Colors and sizes are set in
[`style.css`](https://github.com/amila/search-monkey/blob/main/src/search_monkey/server/static/style.css) and
[`control.css`](https://github.com/amila/search-monkey/blob/main/src/search_monkey/control/static/control.css).
How pages behave, such as guided steps and waiting, is in [How pages behave](contributing/design.md).

## Principles

1. **One thing to look at.** Gold marks the one thing to press on a page or in a window. Everything else is a plain button or a link.
2. **Say what it is for.** Every page, section and form does, in a sentence.
3. **One step at a time.** What takes several decisions is a [guided flow](contributing/design.md#guided-flows).
4. **Nothing happens in silence.** After a press, people [see what is going on](contributing/design.md#while-people-wait).
5. **A word beside every color.** No state is told by color alone.

## Colors

Each color has a name, and a value for light and for dark. The page follows the setting of the device. In each swatch, light is on the left.

![The colors of Search Monkey, each in light and dark](media/design-colors.svg)

Use the name, never the value. Gold is not a color for text.

### Pages and text

| Name | Light | Dark | For |
|---|---|---|---|
| `--ground` | `#ffffff` | `#1a1310` | Behind the page |
| `--panel` | `#ffffff` | `#251c17` | Panels, fields and plain buttons |
| `--ink` | `#2b1a11` | `#f6ede5` | Text |
| `--soft` | `#65544a` | `#c9b9ab` | Text that explains |
| `--line` | `#dfe3e4` | `#43352b` | Lines around panels and between rows |
| `--edge` | `#84766c` | `#8f7c6c` | Frames of fields and buttons |
| `--tint` | `#eef7fb` | `#33281f` | Hover, closed tabs, the monkey's ring |

### Gold: look here

| Name | Light | Dark | For |
|---|---|---|---|
| `--action` | `#ffc12e` | `#ffc12e` | The main button and the ring of the question box |
| `--action-edge` | `#a87000` | `#ffc12e` | Their frame |
| `--on-action` | `#2b1a11` | `#2b1a11` | Text on gold |
| `--highlight` | `#ffdc7d` | `#ffc12e` | The words an answer came from |

### Menu

| Name | Light | Dark | For |
|---|---|---|---|
| `--side` | `#e4f4fb` | `#120d0a` | Behind the menu |
| `--side-soft` | `#5f4a3c` | `#bfae9f` | Menu text and headings |
| `--side-on` | `#ffffff` | `#3a2c22` | The open page |

### Links and states

| Name | Light | Dark | For |
|---|---|---|---|
| `--accent` | `#0a5f83` | `#8fd6f2` | Links, progress, what is done |
| `--on-accent` | `#ffffff` | `#1a1310` | Text on it |
| `--good` | `#1d6b45` | `#7fdcab` | Fine |
| `--warn` | `#8a4b00` | `#ffcf70` | Look at this |
| `--bad` | `#b0261d` | `#ff9b8c` | Wrong, or it deletes |
| `--on-bad` | `#ffffff` | `#2b1a11` | Text on it |

### Charts and test results

| Name | Light | Dark | For |
|---|---|---|---|
| `--right` | `#1d6b45` | `#2f7d57` | A right answer |
| `--wrong` | `#b0261d` | `#ff9b8c` | A wrong one |
| `--ring` | `#dfe3e4` | `#43352b` | The empty part of a gauge or bar |
| `--arc` | `#a87000` | `#ffc12e` | The line of a chart |

## Type

| Font | For |
|---|---|
| Atkinson Hyperlegible Next | Everything people read. Its letters are hard to mix up. |
| Bricolage Grotesque | Titles of pages and panels, and the name at the top of the menu |
| The system's monospace | Addresses, keys and logs, which people copy |

Both fonts are under the SIL Open Font License and come from Search Monkey itself, so nothing is loaded from elsewhere.

| Text | Size |
|---|---|
| Page title | 30px, bold |
| Panel title | 20px |
| Body, fields and buttons | 16px |
| Notes beside things | 12 to 14px, only for short facts |

## Shape and size

| What | Value |
|---|---|
| Corners of panels, lists and windows | 14px |
| Corners of buttons, fields and menu items | 10px |
| Height of a button | at least 44px. Small ones inside a line, such as **Copy**, are lower |
| Height of a field | at least 48px |
| Icons | 19px, line drawings, in the color of the text beside them |

**A heading is never smaller or fainter than the text under it.** A panel's heading is 20px, a heading inside a panel is 16px and bold. Only
text that explains is smaller, and it goes under what it explains. A test checks the sizes of headings.

Settings that belong together are rows of one panel, not a panel each: the name of the setting, what it is now, and one button or an arrow to its page.

Panels have a thin line and no shadow. Only a window over the page has one.

## Parts

| Part | Use it for | In the code |
|---|---|---|
| Main button | The one thing most people came to do, such as **New monkey** | `primary` |
| Plain button | Everything else | `button`, `.button` |
| Delete button | What cannot be undone | `danger` |
| Question box | Where people type a question. It has the gold ring | `.composer`, `#ask-box` |
| Panel | One subject | `.panel` |
| Setting row | One setting of a panel. On a monkey's home the whole row leads to its section, such as **Who can ask** | `.setting`, `.section` |
| Summary | What a section of a monkey begins with: how it is now, in a line or two. Tinted, without a line around it | `.now` |
| Filter | Which part of a list to show, such as **Could not be read**. The chosen one is dark | `.chips` |
| Monkey list | One list, each with a ring: gold when running, dashed when not | `#cards`, `.disc` |
| State | A dot and a word, such as **Ready to ask** or **Stopped** | `.state` |
| Learning | A turning ring beside the state | `.learning` |
| Tabs | The parts of one thing, like the tabs of folders | `.tabs` |
| Steps | Where a guided flow is. The open step is gold | `.steps` |
| Ladder | The steps to something bigger than a form, each a panel with its state and its button. The one to do has a gold edge, and the later ones a dashed line | `.ladder`, `.rung` |
| Hint box | What is good to know here: plain, good or a warning | `.hint-box` |
| Choice | One of a few answers, each with a line on what it means | `.kind` |
| Back button | One step back, above the title of a page inside another. It names where it goes. No trail of links | `.crumb` |
| Status badge | A dot and a word under the name in a monkey's menu, such as **Ready to ask** or **Learning** | `#state`, `.status-pill` |
| Saved | A notice in the bottom corner, which stays until closed or people go elsewhere. Never a line above the title | `data-said`, `.said` |
| Few numbers | Buttons side by side, one already picked, not a drop-down. The main button says the number | `.choose` |
| Problem | What went wrong, beside where it happened | `.alert`, `.bad` |
| Window | A short question, or waiting | `dialog` |

## Layout

The menu is on the left, and on top on a phone. A page starts with its title, the main button on the right, then one line on what the page is for.

## Words

- Short sentences and plain words. No terms of search or of servers where an everyday word does.
- A button says what happens: **Create monkey**, not *Finish*.
- A problem says what happened, to which thing, and what to do.
- Capitals only start sentences and names.
- On the web page an agent is a *monkey*.

## Changing the system

Change the values in the style sheets and this page together. A test fails if a color here and in `style.css` differ.
