# Contract v46: Music Video (M28)

A song to a finished video: performers sing its lines and act its story, cut on the beat, the song itself as the sound.
Access: the `video` right. API tokens: GET needs `read`, everything else `generate`.

| Method and path | What it does |
|---|---|
| `GET /api/music-videos/options` | looks, shapes, languages, limits, and estimated minutes per length and quality |
| `POST /api/music-videos` | 201, starts at once. `song_id` (a Library song), `length` whole / 30 / 60, `lyrics`, `language`, `performers` (up to 2: `name`, `media_id` or `character_id`, `sings` auto / him / her / both / none), `adults` (required with photos), `idea`, `title`, `look`, `aspect` 16:9 / 9:16 / 1:1, `captions`, `quality` standard / high |
| `GET /api/music-videos` / `GET /api/music-videos/{id}` | list / everything about one; poll while `status` is `running` |
| `POST /api/music-videos/{id}/continue` | carry on after a stop, or make the changed shots and join the video again |
| `PATCH /api/music-videos/{id}` | `title`, `captions` |
| `PATCH /api/music-videos/{id}/shots/{shot}` | mark one shot to be made again: `{}` as described, `scene`, `change` (the picture there is), `action` or `keep_picture` (only the movement), `people`. Nothing is made until `continue` |
| `GET /api/music-videos/{id}/file/srt` | the words as subtitles |
| `DELETE /api/music-videos/{id}` | the finished video stays in the Library's Music Videos folder |
| `POST /api/jobs/{job.id}/cancel` | stops the job and everything it started; what is finished is kept |

- `status`: running, done, failed, idle (cancelled, or changes waiting). Stages: song, story, performers, pictures, shots, final.
- `changes` counts what waits for `continue`.
- Songs of 15 seconds to 6 minutes. Lyrics may say who sings: `[verse: him]`, `[chorus: both]`, `[bridge: her]`.
- Shot kinds: `sing` (lip-synced), `together`, `story` (one performer), `place`.
- Couples act romance the way film songs do, and only when everyone clearly looks grown up. Devotional and children's
  songs never have any.
- The writer may be busy with other work: the job then waits up to an hour, with that as its message.
- MCP: `make_music_video`, `get_music_video`, `list_music_videos`, `edit_music_video_shot`, `continue_music_video`.
