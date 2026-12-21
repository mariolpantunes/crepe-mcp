Read when: creating, checking or exporting a draw.io diagram (server `crepe-diagrams`, 3 tools; script `scripts/dg.py`).

# Diagrams

```
build(path, xml=... | cells=[...])  ->  compile(path, output_path, format)        diagrams(path)
```

`build(path, xml=...)` writes a new file; `build(path, cells=[{id, value, x, y, width, height, style}])` adds or changes cells, `{id, source, target}` adds an edge, `{id, delete: true}` removes a cell and its edges. The file is checked before it is written. `diagrams(path)` lists pages, cells and problems.

## Export settings for slides and documents

```
compile(path="/abs/diagram.drawio", output_path="/abs/diagram.png",
        format="png", transparent=True, scale=2.0, border=4)
```

- `format`: `png` (default), `svg` (vector), `pdf`, `jpg`, `html`, `xml`. `all_pages=true` is for pdf and html only; `page` is 1-based.
- Keep `transparent=True` (the default) for PNG and SVG: it embeds in slides without a white box. Turn it off only when a white background is wanted.
- `scale=2.0` gives high-DPI images for slides. `border` pads the drawing in pixels. `embed_diagram=true` keeps the source inside png, svg or pdf.
- Embed the result with an absolute path: `![Caption](/abs/diagram.png){width=80%}`.

## Structure of a hand-written `.drawio`

Every file needs the two base cells; content cells use `parent="1"`. Missing either gives empty exports.

```xml
<mxGraphModel><root>
  <mxCell id="0"/>
  <mxCell id="1" parent="0"/>
  <!-- your cells: parent="1" -->
</root></mxGraphModel>
```

The check also reports duplicate cell ids and layer hierarchy errors.

## Generating figures: `scripts/dg.py`

Use it for programmatic diagrams (flows, architectures). Two ways:

```
scripts/dg.py spec.json out.drawio              # JSON spec, run with: uv run <skill>/scripts/dg.py
```

```json
{"name": "arch", "width": 1200, "height": 400,
 "boxes": [{"id": "a", "label": "Client", "x": 40, "y": 40, "w": 200, "h": 60, "style": "blue"},
           {"id": "b", "label": "Server", "x": 400, "y": 40, "w": 200, "h": 60, "style": "green"}],
 "edges": [{"from": "a", "to": "b", "label": "request"}]}
```

Or from Python: `sys.path.insert(0, "<skill>/scripts"); from dg import Diagram`, then `d.box(...)`, `d.edge(a, b, "label")`, `d.save("fig.drawio")`. Styles are the names in `PALETTE` (`blue navy purple red green orange yellow grey white none`) or a raw draw.io style string. Then `compile` as above.
