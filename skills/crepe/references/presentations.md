Read when: building, editing or compiling a slide deck (server `crepe-presentations`, 3 tools).

# Presentations

## Workflow

```
build(meta={title, ...}, slides=[{title, content}, ...]) -> presentation_id and the slide titles
compile(presentation_id, output_path, format, previews?) -> checks, then writes 'pdf' or 'pptx'
presentations(presentation_id?, action?)                 -> list, show, export, duplicate, delete
```

`meta` makes the title page: do not add a slide for it. `slides` are appended.
Change a deck with `build(presentation_id, edits=[...])`; each has `op` and `index`: `set` (title, content; an omitted one stays as it is), `insert` (title, content), `delete`, or `move` (to). Edits apply in order; all are checked first, and if one fails while applying, the error says which were already applied.
`meta` holds title, subtitle, author, institute, date; author and institute default to the user's own values.
`build(presentation_id, source_path=... | markdown=...)` replaces all slides by splitting on `##` and bare `#` headings.
`presentations(id, slides=[0, 3])` shows those slides in full; `action="export"` returns the Markdown and `config.yml` (and writes them to `output_dir`); `action="delete"` needs `confirm=true`.

## Slide content (Pandoc Markdown, `--slide-level=2`)

In each slide, `title` becomes the `##` heading and `content` is the body.

````markdown
- bullet                       (plain list)
> - first                      (incremental: reveals one at a time)
> - second
Inline code `x = 42`, math $E = mc^2$, display math:
$$ \nabla \cdot \mathbf{E} = \frac{\rho}{\varepsilon_0} $$

```python
def hello():
    return "world"
```

![Caption](/absolute/path/image.png){width=80%}

:::: {.columns}
::: {.column width="50%"}
Left
:::
::: {.column width="50%"}
Right
:::
::::

::: notes
Speaker notes. PDF only.
:::
````

- A section divider is a slide whose `content` is only `# Section Title`. Do not wrap it in `##`.
- Tables are GitHub-style pipe tables.

### Forbidden (raw LaTeX works only for PDF and disappears in PPTX)

| Do not write | Write instead |
|--------------|---------------|
| `\includegraphics{...}` | `![](/abs/path.png)` |
| `\begin{center}...\end{center}` | a fenced div `::: ... :::` |
| `\begin{columns}...\end{columns}` | `:::: {.columns}` |
| `\textbf{...}`, `\textit{...}` | `**bold**`, `*italic*` |

## Compile

| `format` | Engine | Notes |
|----------|--------|-------|
| `pdf` | pandoc + lualatex + Beamer | `theme` (default `moloch`; any installed Beamer theme) and `highlight_style` (`tango`) apply here only. Takes several seconds. |
| `pptx` | pandoc PPTX writer | No raw LaTeX. `reference_doc` is an optional `.pptx` template for styling. |

`output_path` must be absolute. `previews=true` also renders the slides as PNG; PPTX rendering needs LibreOffice. Without `output_path`, `compile` only checks.

The check parses every slide and reports forbidden LaTeX, images that do not exist and broken slide structure, with `slide_index` and `line`. Fix with `build` (`edits`, `op="set"`), then compile again.
