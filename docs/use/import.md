# Move an agent in

An agent that runs on its own can move in, with its documents, check questions and history. What a model wrote
about its documents comes along too, so no model has to read them again. Its folder is only read, and its API key stays there: an
administrator adds the provider first, under **Model providers**. Make an API token with the role operator, then:

```bash
MONKEY_TOKEN=... search-monkey import path/to/agent --to http://localhost:8400
```

It is ready to look over, and not started; `--start` starts it too. To use a document store instead of uploading, add
`--server-folder DATASOURCE=NAME`. Give access again afterwards: who has which role is not brought along.
Stop the old one when the new one works.
