# File formats

Agents that search by words and those that search by meaning read the same kinds of file. There is nothing to set.

| Kind | Files | What an answer cites |
|---|---|---|
| PDF | `.pdf` | The page: "p. 3" is the third page of the file, whatever number is printed on it |
| PowerPoint | `.pptx` | The slide, by its place in the file |
| Word | `.docx` | The part of the document, with the headings it is under |
| Word, older kind | `.doc` | The part of the document |
| Web page | `.html`, `.htm` | The same, and the address it was saved from, if the file says so |
| Markdown | `.md`, `.markdown` | The part, with its headings |
| Text | `.txt` | The part, with how it begins |

Other files are left alone and listed by `ingest` and on the web page. For Excel, older PowerPoint files (`.ppt`) and
anything else, save a copy as one of these kinds.

## Opening a cited document

Each citation is a link, in the answer and in the list below it. It opens the document where the answer was found: beside the answer on a wide screen, and in a new tab otherwise. There is nothing to set.

| Kind | What opens |
|---|---|
| PDF | The cited page, as a picture, with the passage marked. The file itself is not handed out |
| Word | The document, drawn in the browser, with the passage marked. It looks close to Word, but not the same, above all where pages break |
| Everything else | The text that the agent read, a part or a slide at a time. Layout, pictures and charts are missing |

- **The passage is highlighted.** A citation names a page, so Search Monkey picks the lines whose words and figures are closest to the sentence of the answer. It is a guess, and nothing is
  marked where no lines are close, as on a scanned page or where the answer says it in other words. Only someone who may see the question gets the marks.
- **Access is checked at each click**, and not when the answer was given. Someone who is sent the link signs in, and sees the document only if they may use its datasource.
- Whoever can see a page can copy it. A Word file is sent to the browser to be drawn, so they could also save the file.
- A Word file over 20 MB, or a file that was moved since it was read, is shown as text.
- Claude Code and other AI tools get the same link with each source. An agent has to be [upgraded](../deploy/maintenance.md) once before it can show documents.

## Files without pages

Word, web pages, Markdown and text have no fixed pages, so they are divided into parts of up to about 4,000 characters. A part begins at a
heading where there is one, and short sections share a part. A citation is then like "[Handbook, part 3: Leave > Holidays]". Where a file has to be
named by page, such as in [test questions](checks.md), the number of the part goes in `pages`.

- **Word:** tables, footnotes and the numbers of clauses and lists are read too. Headers, footers, comments and removed text are not.
- **Older Word (`.doc`):** text, tables and footnotes are read. Headings are not told apart from other text, and the numbers of lists are left out.
  Files with a password, or from before Word 97, are not read. Save the file as `.docx` for a better result. It opens as text when cited.
- **PowerPoint:** tables and the speaker's notes are read too.
- **Charts** made in Word (`.docx`) or PowerPoint are read as tables of their numbers, from the file itself. No model is needed.
- **Pictures** in `.docx` and `.pptx` files are read by a model, as [those in PDFs](#pictures-in-pdfs) are. A picture that is used several times is read once, where it is first. Small ones such as icons, and drawings of kinds such as EMF, are left out.

**Markdown with pages.** If a line `<!-- search-monkey-page: 1 -->` stands before the text of each page, or `search-monkey-slide`, the file is divided there and cited by page. The step
[Convert to Markdown](../use/connectors.md#convert-to-markdown) of a connector writes them.

## Web pages

Menus, sidebars, comments and footers are left out where the page marks or names them as such. Some still get through, since every site is built
in its own way: [how well this works](../how/results.md#reading-other-kinds-of-file). Scripts are not run, so a page that shows its text only after loading has to be saved
from a browser.

A citation leads to the original page if the file begins with its address, before anything else but other comments and the doctype. Browsers write such a line
when they save a page. A program can write this one:

```html
<!-- search-monkey-source: https://example.com/leave -->
```

What a page says of its own address elsewhere is not used, since it could be any address.

## Pictures in PDFs

Scanned pages, charts and diagrams that are saved as pictures in a PDF are skipped unless you name a vision model
in `agent.yaml`:

```yaml
ingest:
  vision_model: qwen3.5:9b
```

For the [commands without an agent](../reference/cli.md#command-line-without-an-agent), it is `SEARCH_MONKEY_VISION_MODEL` in `.env`.

The same model reads the pictures inside Word (`.docx`) and PowerPoint files.

- The model always runs in Ollama, so no page image is sent to a hosted service. Use the same name
  as your answering model if that is a local one, so that only one is loaded.
- It reads each page with a picture over at least 5% of it, about 20 seconds a page on an M1 Pro.
  This is done once; the readings are kept in `figures.json`, and an interrupted run carries on.
- What it reads is added to the page's text, so it is searched and cited like the rest. An answer
  that cites such a page says so, because the model can misread. Values estimated from a chart
  without printed numbers are marked `~`.
- Charts drawn as shapes, not saved as pictures, are not read. Their labels are often in the text.

The reader is chosen by file extension in `extract.py`, and the index only ever sees plain text, so
[another format](../contributing/recipes.md#read-another-kind-of-file) needs only another reader.
