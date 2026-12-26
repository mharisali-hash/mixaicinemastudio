# Contract v45: Comics (M26)

One idea to a finished, lettered comic book: page pictures, a PDF to read and a PDF booklet to print.
Access: the `image` right. API tokens: GET needs `read`, everything else `generate`.

| Method and path | What it does |
|---|---|
| `GET /api/comics/options` | styles, sizes, languages, page counts with estimated minutes |
| `POST /api/comics` | 201, starts at once. `idea` or `script`; `pages` 1-24 (cover included), `language`, `style`, `size`, `title`, `author`, `cover`, `character_ids` (up to 4) |
| `GET /api/comics` / `GET /api/comics/{id}` | list / everything about one; poll while `status` is `running` |
| `POST /api/comics/{id}/continue` | carry on after a stop or a cancel, or draw missing panels |
| `POST /api/comics/{id}/dialogue` | 202. Writes speech for the pages that have little (`quiet: true` on the comic); words and pictures already there stay. 409 when no page is quiet |
| `PATCH /api/comics/{id}` | `title`, `author`; the cover is lettered again |
| `PATCH /api/comics/{id}/pages/{page}` | `layout`, one of the page's `layouts` |
| `PATCH /api/comics/{id}/panels/{panel}` | `lines` (all of them, in reading order): `{id?, kind, who?, text, x?, y?}`; x and y are the balloon's middle in shares of the panel |
| `POST /api/comics/{id}/panels/{panel}/redraw` | 202. `{}` again, `scene` from a new description, `change` an edit of the picture there is |
| `GET /api/comics/{id}/file/{read,booklet,zip}` | downloads |
| `DELETE /api/comics/{id}` | its pages stay in the Library's Comics folder |
| `POST /api/jobs/{job.id}/cancel` | stops the job and all its pictures; what is finished is kept |

- `status`: running, done, failed, idle (cancelled). Stages: story, cast, panels, pages.
- Edits answer with the whole comic. 409 while it is being made. 422 for refused words.
- Only redraw and continue use the GPU; words, layout, title and downloads don't.
- MCP: `make_comic`, `get_comic`, `list_comics`, `edit_comic`, `edit_comic_panel`, `continue_comic`.
