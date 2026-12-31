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

Give each input a document that the agent has read, named as `search-monkey docs --agent my-agent` lists it. The result lists each
rule with its verdict, those that are broken first, and the words of the contract it was judged from. **Check the results.** A quote
is checked to be on its page, but a model can still read it wrongly.

## What is in a recipe

A folder with `recipe.yaml`, written in the [Open Workflow Specification](https://github.com/open-workflow-specification/specification),
and a `SKILL.md` for each skill under `skills/`. See [the example](https://github.com/amila/search-monkey/blob/main/src/search_monkey/recipe_library/check-a-contract/recipe.yaml).

Only a small part of the specification runs:

- `call: use-skill:1.0.0@default`, which gives the model one skill's instructions.
- `for`, to repeat a step for each thing in a list.
- `${ .name }`, `${ $name }` and `${ $workflow.input.name }`.

Anything else, such as scripts and web calls, is refused. Nothing in a skill is run.

## Limits

- Each document must be short enough for the model to read at once: about twice `num_ctx` characters. A longer one is refused, never cut short.
- The web page runs only the built-in contract check, one at a time for each monkey.
