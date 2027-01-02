# Jobs and recipes

A recipe is a job that an agent does with its documents, step by step, such as checking a contract against your rules. The
steps are followed by code, so none is skipped. A model judges inside each step. This is a first version.

## On the web page

The web page calls a recipe a **job**: a ready-made task that the monkey does in several steps. It runs only when someone starts it, never because
someone asks a question. Use **Ask** for a question, and a job for work that you do again and again in the same way. On a monkey's page, choose **Jobs**.

- **Use** a job: choose the documents it asks for, then **Run**. You can leave the page while it works, and [a notice](../get-started/first-monkey.md#when-something-takes-a-while) tells you when it is done. You see only documents that you may use.
  The result is kept until you run another job or the monkey restarts.
- **New job** (those who manage the monkey): give it a name, and under **Say what you want** describe it. The monkey's model writes it on the canvas.
  Write again to change it, or press **Undo**. The model gets what you write and the job, no documents. Check it, then try it before you save.
  You can also click or drag boxes onto the canvas, and pull a line from a box to each step that reads it. Boxes are what
  people give, and steps: **Read**, **List**, **Check** and **Summarise**. Pick a box to say what it does, what it gives back and whether it is
  repeated for each document or point. The one step with no line going on is what people see. **Try it** runs the job before it is saved. Click an empty part of the canvas to say what the job is for and cannot do.
- **Edit** changes a job that was made this way. One written by hand is changed in its file.
- **Save as a file** and **Add a job from a file** pass a job to another monkey or another Search Monkey. The file holds the recipe and its skills,
  no documents.

**Check a contract** is built in. A monkey made before this needs an upgrade to have **Jobs**.

## On the command line

```bash
search-monkey recipe src/search_monkey/recipe_library/check-a-contract --agent my-agent -i contract=contracts/new.pdf -i rules=contracts/rules.docx
```

Give each input a document that the agent has read, named as `search-monkey docs --agent my-agent` lists it. Repeat `-i` for an input that takes several documents.
The result of a contract check lists those that are broken first, with the words of the contract they were judged from. **Check the results.** A quote
is checked to be on its page, but a model can still read it wrongly.

## What is in a recipe

A folder with `recipe.yaml`, written in the [Open Workflow Specification](https://github.com/open-workflow-specification/specification) 1.1,
and a `SKILL.md` for each skill under `skills/`. See [the example](https://github.com/amila/search-monkey/blob/main/src/search_monkey/recipe_library/check-a-contract/recipe.yaml).
The file is checked against the specification's own schema.

A recipe must describe itself, or it is refused:

| Field | Says |
|---|---|
| `document.title`, `document.summary` | What it is for |
| `document.metadata.limits` | What it cannot do |
| `title` of each input | What people give it |
| `metadata.says` on each step | What the step does |

Each input has an `x-kind`: `document` (one), `documents` (several) or `text`, which is the default.

A step calls `use-skill:1.0.0@default`. In `with`, `skill` names the skill, `returns` is the form of the answer (types, `properties`,
`items` and `enum`, from JSON Schema), and everything else is what the skill is given. A document is given as its pages. Wherever the
answer has `quote` and `page`, the quote is checked to be on that page.

Only part of the specification runs:

- `call: use-skill:1.0.0@default`.
- `for`, to repeat steps for each thing in a list.
- `if`, `input.from`, `output.as` and `export.as`, with the data passing between steps as the specification says.
- Expressions in [jq](https://jqlang.org/manual/), such as `${ $context.rows }`. Each runs apart, without environment variables, with
  five seconds at most, and may not load modules.

Anything else, such as `switch`, `fork`, scripts and web calls, is refused. Nothing in a skill is run.

What a loop gives is what its last round gives. To keep one result for each thing, add to `$context` with `export` and give it back
with `output`, as the example does.

## Limits

- Each document must be short enough for the model to read at once: about twice `num_ctx` characters. A longer one is refused, never cut short.
- A monkey runs one job at a time, and holds at most 30 added jobs.
- A job made on the web page has up to 20 steps and 6 inputs, without conditions or expressions of its own. Write `recipe.yaml` for those.
- A job is added to one monkey. Added jobs are kept beside its history.
