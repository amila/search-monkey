# File formats

Only PDF is read for now, and "p. N" in a citation is page N of the file. Other files are left
alone and listed by `ingest` and on the web page. The text comes from the PDF itself.

**Scanned pages, charts and diagrams** saved as pictures are skipped unless you name a vision model
in `agent.yaml`:

```yaml
ingest:
  vision_model: qwen3.5:9b
```

For the [commands without an agent](../reference/cli.md#command-line-without-an-agent), it is `SEARCH_MONKEY_VISION_MODEL` in `.env`.

- The model always runs in Ollama, so no page image is sent to a hosted service. Use the same name
  as your answering model if that is a local one, so that only one is loaded.
- It reads each page with a picture over at least 5% of it, about 20 seconds a page on an M1 Pro.
  This is done once; the readings are kept in `figures.json`, and an interrupted run carries on.
- What it reads is added to the page's text, so it is searched and cited like the rest. An answer
  that cites such a page says so, because the model can misread. Values estimated from a chart
  without printed numbers are marked `~`.
- Charts drawn as shapes, not saved as pictures, are not read. Their labels are often in the text.

The reader is chosen by file extension in `extract.py`, and the index only ever sees plain text, so
another format needs only another reader.
