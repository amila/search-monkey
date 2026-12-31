# Recipes

A recipe is a job that an agent does with its documents, step by step, such as checking a contract against your rules. The
steps are followed by code, so none is skipped. A model judges inside each step. This is a first version.

## On the web page

On a monkey's page, choose **Check a contract**, then the contract and your rules among its documents, and **Check**. Keep the page open while it
works. You see only documents that you may use. The result is kept until you start another check or the monkey restarts. A monkey made before this
needs an upgrade to have the button.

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
- The web page runs only the built-in contract check, one at a time for each monkey.
