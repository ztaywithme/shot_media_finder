# Shot Media Finder

Find one real video clip for a shot of a visual plan. If no clip passes, find one real still image. If neither passes, report that nothing was found and why.

## What you do and what the scripts do

- You read frame sheets and pictures, decide what they show, and give scores.
- The scripts search, filter, download, cut, measure, keep the clock and write the result. Never do a script's job by hand: no manual yt-dlp, curl, ffmpeg or web search for this task, and never edit files in the state folder.
- Run every command from this skill's folder as `bash run <script.py> …`. Each command prints one JSON object. Read `next` and `clock` in every answer.
- The scripts apply the acceptance thresholds. Give the scores you would defend; never raise a score to make a candidate pass.
- Never accept or score a video by its title, description or thumbnail: only frames count. A title or the metadata can rule a video out only when it plainly shows another subject or another kind of video. A video of the right kind is looked at (`video_coarse.py`) before it is rejected.

## Rules that are always in force

- Work on one shot at a time. `shot.py begin` answers `busy` when another shot is open: finish that one first.
- Pass the `yield_ms` from the command table with every command, so the result comes back in the same call.
- If a command answers `step_running`, an earlier command is still working. Wait for its result. Do not start another step.
- Send the commands of a shot one after the other, each when the one before has answered. Two sent together are worked off one after the other all the same (a judgement waits for a step that is at work), so nothing is gained.
- A shot returns three media unless the request names another number ("1 media", "5 media"): then open it with `--min-media N`. `shot.py begin` answers `media_wanted`. `shot.py judge` and `video_clip.py` answer `media_ready`, `media_wanted` and `stop_lane`. `stop_lane: true` means enough media are ready: go to finish. While fewer are ready and the clock allows, go on: the next candidate, the next search round, then the other lane. Videos and pictures count together. Never lower a score or skip a hard code to reach the number: a shot that ends with fewer media than wanted is a correct result.
- Obey the clock. If a video command answers `no_time`, go to the image lane. If an image command answers `no_time`, run `shot.py finish`. Do not retry a refused step.
- A hard violation always rejects, whatever the scores.
- One stretch of film, and one picture, serves one shot of a plan. A shot opened with `--plan` knows what the plan's other shots already chose on this machine. `brief.used_by_other_shots` names the media of the shot's own unit; `video_meta.py` and `shot.py judge --stage coarse` list `used_in_other_shots`, the stretches of that video that are taken. A take that overlaps one is refused (`take_used_in_another_shot`): choose `--in`/`--out` outside it, another take of the same video is fine. A picture another shot has is left off the thumbnail sheets and refused by the judge (`picture_used_in_another_shot`).
- One source video serves at most two shots of a plan (`video.max_shots_per_source`). A video that has that many is dropped from the search results (`dropped.source_used_up`); `video_meta.py` rejects it unread (`source_used_in_2_shots`) and the judge refuses it (`source_used_in_other_shots`). Do not look for a way around it: go on to another video.
- A picture that `image_full.py` blocks failed a measured gate. Do not try to bring it back.
- End your reply with the `result` object that `shot.py finish` printed, copied exactly. Do not retype URLs, times or scores.
- When the request asks only for the chosen media, or for "shot N" of a plan, end your reply with the `answer` object that `shot.py finish` printed instead, copied exactly, in one `json` code block, and add nothing after it.
- Cookies, proxies and keys live in the state folder, never in this folder.

## Flow for one shot

1. Check the machine: `bash run doctor.py preflight`. If `ok` is false, report `problems` and stop.
2. Open the shot: `bash run shot.py begin --shot /path/shot.json` (or `--plan PLAN.json --shot-id ID`, or `--plan PLAN.json --shot-no N`: the shots of a plan count from 1 in the order they stand in the file, and the answer names the `shot_id`). Add `--min-media N` when the request names a number of media; without it the shot wants three. Read `brief`: it holds the narration, subject, truth class, duration needed, hard constraints and what must not appear. `lanes` says which lanes this shot allows. A `result` with status `skipped` means the shot has no searchable source: report it and stop.
   A request that lists the videos to look at is opened another way and is not searched: see "A request that brings its own candidates".
3. Run the video lane if `lanes` contains `video`.
4. Run the image lane if `lanes` contains `image` and fewer than `media_wanted` media are ready (with one media wanted: if no video is ready).
5. Close: `bash run shot.py finish`. Print its `result`. When fewer media than wanted are ready while work and time are left, `finish` answers `work_left` and lists `todo`: do what it names, then finish again. Only `finish --force` closes such a shot, and its result then says `incomplete`.

### Video lane

1. `search.py --lane video`. It lists new candidates in reading order and names `unresponsive_engines`. When the titles already show that some candidates cannot serve the shot (a modern explainer where period footage is asked, another subject), dismiss them without downloading anything: `shot.py shortlist --lane video --keep v03,v08 --reject-rest OFF_INTENT` keeps the named ones in that reading order and rejects every other unread one.
   Dismiss by title only what is plainly another subject or another kind of video: an explainer, a repair, a sound effect, a stock preview, a short about something else. A demo, test, review or how-to of the right kind of thing stays, even when its title does not name what the shot must show: what such a video shows is found in its frames.
   When the `youtube` engine gave nothing in this round, the script asks YouTube's own search through SerpApi by itself and says so in `youtube_backup`: `used: true` means candidates of the engine `serpapi` stand in for it, read them like any other. `used: false` names in `reason` why nothing stood in (`no_key`, `quota`, `bad_key`, `unreachable`); there is nothing for you to do about it, go on with the candidates you have and report the `reason` with the result.
   In round 2 the script does the same for `google videos`, which Google keeps closed to SearXNG: Google's results on YouTube come through SerpApi as candidates of the engine `serpapi.google`, and `google_backup` reports it in the same words. Read those candidates like any other.
   For a shot whose plan allows `stock_video`, the script also sends the round's queries to Pexels' stock footage and says so in `stock`: `used: true` means clips of the engine `pexels` (host `pexels.com`) are among the candidates; `used: false` names the `reason` (`no_key`, `rate_limit`, `bad_key`, `unreachable`), and there is nothing for you to do about it. A stock clip is a few seconds of footage without sound. It has no subtitles, chapters or description, so skip `video_subs.py`; `video_coarse.py` lays the whole clip out second by second; the rest is the same: windows, fine frames, `--in` and `--out`, the scores, the clip. Its title is the name its maker gave the clip's page: trust the frames, not the title. Stock footage is made in our time: it is `--source-kind original` and `representative` at best, never `evidence`, and its period is judged by the brief's `era_level` like any other video's. Plain B-roll (a road, a street, hands, a shop) is what it is good for; a named model or a dated event is not found there.
2. For the next unread candidate, `video_meta.py --cand vNN`. Several ids may be named in one call, but name at most four: reads of YouTube are several seconds apart and the step has 40 s. A video the call had no time for comes back with `skipped` and is listed in `unread`; it is not rejected, read it with the next call. Read title, uploader, date, description and chapters. Decide the source kind:
   - `original`: the footage itself (period film, newsreel, advert, home movie, the uploader's own camera).
   - `compilation`: a recent explainer, documentary or nostalgia video narrated over pictures taken from elsewhere.
   - `other`: anything else.
   Note whether the description or title says imagery is AI-generated.
   A rejection of a video you looked at needs `--obs "…"`: one line on what its frames show and why it does not serve. The result carries it next to the reason, so that whoever reads the result knows what was seen.
   After the metadata, go on to the frames (steps 3 and 4). Reject at this point (`shot.py judge --cand vNN --stage coarse --reject CODE`) only what the metadata plainly shows: another subject, another kind of video, AI imagery where it is not allowed. The result marks a video rejected without a look at its frames `(by metadata)`, and one dismissed unread `(by title)`.
3. When someone in the video would say the subject or the action aloud, `video_subs.py --cand vNN --terms "name,action,other wording"`. Hits give spans to look at.
   Always do this for a shot that must show something being done (a key pressed or let up, a tape loaded, a needle lowered): a presenter names the step while doing it, and the sheets of step 4 are seconds apart, so a short action falls between their cells. A term matches whole words only: name the forms it is spoken in (`"pause,paused,release,released,let go"`). Put your windows of step 5 around the hits even when the coarse sheet shows nothing there; `video_fine.py` then shows that stretch second by second. `subtitles: none` or `unavailable` is not an error: go on with step 4.
4. `video_coarse.py --cand vNN` (add `--spans a-b,c-d` for a long video, using chapters or subtitle spans). Read every sheet. Each cell is labelled with source seconds.
5. Name up to 3 windows that could serve the shot: `shot.py judge --cand vNN --stage coarse --windows 120-140,300-318`. If nothing fits: `--reject WRONG_SUBJECT` (or another code).
6. `video_fine.py --cand vNN`. You get one frame per second. A red cell marked CUT starts a new take. `takes` lists continuous takes and their length.
7. Choose `--in` and `--out` inside one take, at least as long as `shot_needs_s` when the footage allows, then judge:
   `shot.py judge --cand vNN --stage final --in 124 --out 131.5 --nf 0.8 --fi 0.8 --eq 0.7 --tf 0.8 --usable-as representative --source-kind original --ai-imagery no --obs "what is seen"`
8. If the verdict is accepted, `video_clip.py --cand vNN`. When it answers `stop_lane: true`, go to finish. Otherwise read the next candidate while time is left; with several media wanted, one video gives one clip, so the next media comes from another video.
9. Read the most promising candidates first. `video_meta.py` answers `videos_read_so_far` and `search_again_after`: when that many videos were read and nothing is ready, run `search.py --lane video --queries "…" "…"` once more with your own rewritten queries. Round 2 asks YouTube again with those queries, and Vimeo, Wikimedia Commons and archive.org besides: write them from what round 1 showed (name a maker or a model, the action on screen, "demo", "close up"), not as a repeat of round 1. For archive.org use short keyword queries of 2 to 4 words.
   After the last round, read on while the clock allows: the clock ends a shot, the number of videos read does not. Keep the unread candidates whose titles name the right kind of thing, read them and look at their frames; dismiss the others as in step 1 (`shot.py shortlist --lane video --keep v41,v44 --reject-rest OFF_INTENT`). Time left over is for looking at more videos, not a reason to stop.
   The scripts hold you to this: while there is time, `--reject-rest` leaves unread the candidates whose titles name the shot's subject (`held_for_reading`, best match first) and dismisses only the others. Read the held ones and look at their frames. One of them that is plainly another kind of video is dismissed by name, with its reason: `shot.py shortlist --lane video --reject v07:OFF_INTENT,v12:WRONG_SUBJECT`. While unread candidates and time are left, `shot.py finish` answers `work_left`.

Prefer B-roll, product and mechanism footage over talking heads. Avoid takes with burned-in captions or a presenter's face filling the frame.

### Image lane

1. `search.py --lane image`, then `image_thumbs.py`. Read the thumbnail sheets. Each cell shows the candidate id, its declared size and host. `failed_why` counts the thumbnails that did not come, by host and by what the host answered; those pictures are out, and nothing is to be done about them. `own_address` counts thumbnails that were taken from the picture's own address because a thumbnail service did not hand them out; nothing is to be done about those either. `still_unread` is the number of pictures that were found and are not laid out yet: another `image_thumbs.py` shows them and costs no search. Run it when the sheet showed the right kind of picture and none good enough; search the next round with your own queries when the sheet showed the wrong kind. After a new round, `image_thumbs.py` lays out that round's pictures first.
   In the round of the web engines the script also sends the round's first two queries to Google Images through SerpApi by itself and says so in `google_images`: `used: true` means pictures of the engine `serpapi.images` are among the candidates, read them like any other; `left_out` counts the pictures of its answers that were not taken (on a blocked host, the thumbnail of a video, too small, beyond the number kept). `used: false` names in `reason` why it gave nothing (`no_key`, `quota`, `bad_key`, `unreachable`, `no_time`, `late`); there is nothing for you to do about it, go on with the candidates you have and report the `reason` with the result. `late` names queries whose answer did not come in time: the script asks them again by itself in this shot's next image round, at no cost, and says `picked_up` there.
   For a shot that shows several things side by side (two products in a split, four portraits) the round's queries are the first search hint of each thing, in turn. The answer's `queries` shows what was asked: when a thing the shot idea names was not asked for, ask for it with `--queries` in the next round.
2. `shot.py shortlist --lane image --keep i03,i07,i11` with the best first, up to 6. Add `--reject i01:WRONG_SUBJECT,i02:WATERMARK` for clear failures. The rest stays in reserve. When nothing else on the sheets could serve, add `--reject-rest WRONG_SUBJECT` instead of leaving a reserve.
3. `image_full.py`. It downloads the originals and measures them. Read the `view` file of each picture that passed. `fetched_from: wikimedia 3840px` means the file is Wikimedia's own 3840 px copy of a wider original; judge it like any other.
4. Judge each one: `shot.py judge --cand iNN --stage full --nf … --fi … --eq … --tf … --usable-as … --crop169 yes --ai-imagery yes|no --obs "what is seen"`. For a document shot add `--text-readable yes|no`.
   `--ai-imagery` says whether the picture was made by an AI image generator, and the judgement is refused without it (`ai_imagery_unanswered`). Look at the full picture before you answer: a generator's mark in a corner (a small four-pointed star, a strip of coloured squares, the words "AI generated"), a page or title that says so, a scene that is staged too cleanly, lettering or dials that fall apart when read. A mark that you only describe in `--obs` changes nothing: when you see one, answer `yes`.
5. When `stop_lane` is true, go to finish. With several media wanted, judge every shortlisted picture that passed `image_full.py` before you search again: pictures already downloaded are the cheapest way to the number.
6. If every shortlisted picture failed, shortlist the next best from the reserve and run `image_full.py` again before searching another round.
7. Next round: `search.py --lane image --queries "…" "…"` with rewritten queries. There are three rounds: web engines, archives, backup engines (archives come first for archive, commons or document shots).

### Document shots

When `brief` says `document_shot: true`, the shot wants a page with printed words on it: a bill, a report's title page, an advertisement, a newspaper page. In every round `search.py` then also searches the scanned books, magazines, catalogues and hearings of archive.org by the words printed on their pages. Those candidates have the engine `archive.org text`; each is one scanned page.

- `text_search` in the answer lists, per query: what was `asked`, the form that answered (`query`; null when nothing did), and how many items and pages it gave.
- The first query is always the plan's `doc_quote`, the words it expects to read on the document.
- Write your own queries for it in this form: `--queries '"dual cassette" "199.95" "high-speed dubbing"'`. Every term stands in double quotes of its own and all of them must be printed somewhere in the same item; words written next to each other without quotes count as one exact phrase. Use two to four terms: a phrase printed on the document, a name, a number. No sentences, no bare years, no words like scan, pdf, advertisement or report.
- `volumes` lists the scanned volumes those pages were cut from, each with its `id`, title and year.
- For a bill or an act the search also looks inside each volume for the words such a document opens with (`start_words`, "Be it enacted") and offers the pages that hold them first; `starts` in `volumes` counts them. Such a page is the first page of a printed bill; read on the sheet whether it is the bill the shot names. A bill's number and title are set in large type that the text recognition often misreads, so queries for the bill number mostly return testimony about the bill.
- A volume is the right one (the hearings on the bill, the catalogue of that year, the report itself) but none of its offered pages is the page the shot needs: look inside that volume before you search another round.
  - By words printed on the wanted page: `search.py --lane image --inside VOLUME --queries '"Be it enacted"' '"one cent for each minute"'`. `VOLUME` is an `id` from `volumes`, or a candidate of that volume such as `i07`. Use words of the page's running text, not its large heading.
  - By leaf numbers, to page through a part of it: `search.py --lane image --inside VOLUME --leaves 9-16` (up to 16 leaves; a candidate's title names its scan page, and the document a hearing is about is usually printed within its first 30 leaves).
  - Then `image_thumbs.py` as usual. Looking inside is not a search round and uses none of the three rounds.
- `image_thumbs.py` lays document pages out upright and lists, for each scanned page, its `title` (item, year, scan page) and `text` (the printed words that answered). Shortlist the page that shows what the shot names, not one that merely mentions it.
- Judge with `--text-readable yes|no`. A page from a later reprint, a book quoting the document or a hearing printing the bill is `representative` at best unless the shot's `evidence_contract` accepts it; say which it is in `--obs`.

## A request that brings its own candidates

Some requests do not ask you to find videos: they list them. Such a request names one shot and, under a line like `CANDIDATES:`, the videos to look at, one link to a line. Most also give the stretch to look at (`range: 02:00–02:20 first, then 00:10–00:25`, `range: full`), a `RESERVE`, rules `H1.`, `H2.` … that a take must pass, preferences `S1.`, `S2.` … that are scored, a line that says when to stop, and an output format of their own. Nothing is searched for such a shot: the scripts look at the videos of the request and at nothing else.

1. Save the request into a file, word for word, with every link and every rule, or take the file it came in. Do not retype links into a command: the scripts read them from the file.
2. Open the shot with it: `bash run shot.py begin --plan PLAN.json --given FILE`. The shot's id is read from the request. When the plan is not on the machine: `bash run shot.py begin --given FILE`; the request's own line, idea and seconds are then the shot. The shot wants one media unless the request or you (`--min-media N`) name another number.
3. Read the answer. `candidates` lists the videos in the request's order, the reserve last, each with `look_first`. `not_taken` lists links the video steps cannot use, with `why`. `brief.request` holds the rules (`hard_rules`, `soft_rules`), the scale and the stop as the scripts read them (`stop_when`). If a candidate or a rule of the request is missing there, say so in your reply.
4. Take the candidates in order. `video_meta.py` without `--cand` reads the next one. Its answer shows `request`: what the request says about the video (`said`), where to look first (`look_first`), what to leave out (`leave_out`). `next` names the command for the first look: the frames of every second (`video_fine.py --cand vNN --window a-b`) when the request names short stretches, the coarse sheets when it names a long stretch or the whole video. When the named stretch shows nothing that serves, look at the whole video (`video_coarse.py --cand vNN`), then name windows as in the video lane.
5. Judge a take as in the video lane (the four scores, `--usable-as`, `--source-kind`, `--ai-imagery`, `--obs`) and add your answers to the request's rules: `--rules H1=y,H2=y,H3=n,S1=2,S2=0,S3=1`. Every `H` and every `S` must be answered, or the judgement is refused (`rules_unanswered`). When the request asks for something to be named (which landmark, which model, which door), say it in `--obs`.
6. When nothing in a video serves: `shot.py judge --cand vNN --stage coarse --reject CODE --obs "what the frames show"`, with `--rules H2=n` when a rule of the request is what it fails.
7. `stop_lane: true` means an accepted take reached the request's bar: run `shot.py finish`. An accepted take under the bar still gets its clip (`video_clip.py`); then go on to the next candidate. When the list is done (`video_meta.py` answers `no_unread_video`) or the clock is out, run `shot.py finish`: it returns the accepted take with the most points, or `not_found`.

What holds for such a shot:

- What the request says about a video (its title, words spoken in it, the second a scene starts) was written from titles and transcripts. Nobody looked at the frames. It tells you where to look and never stands in for the frames: answer every rule, and give every score, from what the sheets show. An `H` rule the frames do not show to be met is `n`.
- One `H` answered `n` rejects the take (`hard:RULE_H3`), whatever the scores.
- The skill's own floors stay in force. A take that passes every `H` and stands under a score floor of its `truth_class`, or under `scoring.min_total`, is rejected all the same.
- The points decide the stop and the order, not the acceptance: `verdict.rules` shows `soft_total` and `reaches_bar`. A request without `S` rules has no bar; the shot then stops as every other shot does.
- `search.py` is refused (`candidates_were_given`), no candidate is put ahead of the others or dismissed with the rest (`shot.py shortlist` refuses `--keep` and `--reject-rest` for videos), and the image lane does not run. When no candidate passes, `not_found` is this shot's answer: do not search for it.
- End your reply with the `answer` object of `shot.py finish`, as for every shot, also when the request names an output format of its own. `answer.given` carries what that format asks for: `chosen` (the link, `in`, `out`, `hard`, `soft`, `score`), `reviewed` (every candidate with the part that was read, its verdict and the reason) and `stopped` (`bar_reached`, `list_done`, `time_limit`, `blocked` or `incomplete`).
- A shot that was finished before answers its old result (`request_not_used: true`). `begin … --given FILE --force` replaces that result with a look at the request's candidates. A shot that is open and searches by itself is not changed either without `--force`.

## How to score

Give four scores from 0 to 1:

- `--nf` narrative fidelity: does the picture serve this line and this shot idea?
- `--fi` factual integrity: is it truly the thing, model, era or event the line is about? Would it mislead a viewer?
- `--eq` editorial quality: composition, a clean frame, a watchable picture.
- `--tf` technical feasibility: resolution, a usable 16:9 crop, enough continuous duration, usable motion.

`--usable-as` is the strongest honest use:

- `evidence`: the exact thing, event or document the line names, with provenance you can point to (title, description, visible text).
- `representative`: the right kind, not claimed to be the exact item; of the right era when the brief's `era_level` is `required` (see below).
- `illustrative`: supports the idea without a factual claim.
- `none`: not usable.

Hard codes (`--hard A,B`), each one rejects: `WRONG_SUBJECT`, `WRONG_MODEL`, `WRONG_ERA`, `WRONG_EVENT`, `MISLEADING_REPRESENTATION`, `FABRICATED_TEXT`, `SPOILS_REVEAL`, `UNSAFE_CONTENT`, `LICENSE_BLOCKED`. Breaking one of the brief's `hard_constraints`, `must_not` or `unit_must_avoid` is the matching hard code. When `exact_required` is true, a lookalike is `WRONG_MODEL` or `WRONG_SUBJECT`.

`WRONG_ERA` follows the brief's `era_level`, the plan's own word on how strict the period in `era` is (`evidence_contract` holds its two parts: when the picture was made, and which period it may show):

- `required`: footage made in, or showing, another period is `WRONG_ERA`.
- `preferred` or `context`: the period is a wish, not a condition. Never give `WRONG_ERA` and never reject for the period: a present-day video of the right kind of thing can serve. Say the era cue in `--obs` and let it weigh on `--eq` as a missed `soft_prefs` entry would.
- A `hard_constraints`, `must_not` or `unit_must_avoid` entry that names a period or forbids later devices stays hard, whatever `era_level` says.
- No `era_level` in the brief (a shot that comes without a plan's evidence contract): `era` counts as required for evidence and representative shots.

`must_show` is what the take has to show for the shot to make its point. `must_show_any` lists the forms it may take: one of them is enough.

Soft codes (`--soft A,B`), each one lowers the score: `WATERMARK`, `BURNED_IN_TEXT`, `LOW_RESOLUTION`, `LITERAL_KEYWORD` (the picture is only the noun that is spoken, while the line means something else), `OFF_INTENT`, `WEAK_COMPOSITION`, `INSUFFICIENT_PROVENANCE`.

The scripts weigh the four scores into one total, take off the penalty of every soft code, and decide. A take or a picture is rejected when a hard code applies, when a score is under its floor for the shot's `truth_class`, or when the total is under `scoring.min_total` (0.65), however the single scores stand. `reject_reason` in the verdict says which (`total threshold: score 0.556 < 0.65`). A clip that weak is not returned: go on to the next window or the next candidate.

For videos also pass `--source-kind` and `--ai-imagery yes|no`; for a picture `--ai-imagery yes|no` is required. What follows from `yes` is the plan's word, `ai_allowed` in the brief: `false` rejects the picture or the video whatever the shot, `true` lets it stand with a penalty, so that a real one wins where both are found. When the brief does not say, AI imagery is rejected for evidence and representative shots and costs the penalty for the others.

The thumbnail of a video (a picture on YouTube's picture host, or one whose page is a watch page) is never offered in the image lane: `dropped.video_thumbnail` in the answer of `search.py` counts them. There is nothing for you to do about it.

In `--obs` write what is actually visible: subjects, readable text, brands and models, era cues.

## Commands and yield_ms

| Command | yield_ms |
|---|---|
| `doctor.py preflight` | 70000 |
| `shot.py begin [--given FILE]`, `status`, `shortlist`, `judge`, `finish`, `plan` | 15000 |
| `search.py --lane video\|image [--queries …]` | 65000 |
| `search.py --lane image --inside VOLUME --queries … \| --leaves a-b` | 65000 |
| `video_meta.py --cand vNN [vNN]` | 45000 |
| `video_subs.py --cand vNN [--terms …] [--dump]` | 30000 |
| `video_coarse.py --cand vNN [--spans a-b,…]` | 95000 |
| `video_fine.py --cand vNN [--window a-b]` | 125000 |
| `video_clip.py --cand vNN` | 125000 |
| `image_thumbs.py` | 50000 |
| `image_full.py [--cand iNN …]` | 65000 |
| `doctor.py full` | 300000 |
| `update.py check` | 130000 |
| `update.py apply` | 600000 |

`shot.py status` shows the clock, the lanes and every candidate at any time. `shot.py status --brief` prints the brief again.

## Reading the result

- `status`: `video`, `image`, `not_found` or `skipped`.
- `wanted`, `count` and `stopped_by` say how many media the shot should return, how many it has, and why it stopped: `enough`, or what kept it short (`time_limit`, `exhausted`, `blocked`, `incomplete`).
- `youtube`, when the shot asked YouTube: `calls` (the metadata of a video, a section, a clip: each one call), how many of them were answered `without_login`, `with_login` (an account cookie was needed), `through_proxy` or were `not_answered`, and `bot_checks`, how often the bot check refused a step. The scripts count this; copy it as it is.
- `answer`, printed next to `result`, is its short form: `{"shot_no", "shot_id", "found", "status", "wanted", "count", "complete", "stopped_by", "youtube", "media": […]}`. `media` is a list, best first, videos before pictures, at most `wanted` entries; it is empty and `reason` is added when nothing was found. `shot_no` is there when the shot was opened from a plan. A shot that was finished before answers the same `answer` again from `shot.py begin`, without a new search; when it is asked for more media than it was finished for, `begin` opens it again by itself (`reopened`): what it found is kept and it has the time of a shot that wants that many, so go on where it stopped.
- `given`, in `result` and in `answer`, is there for a shot whose request brought its own candidates: `chosen`, `reviewed`, `stopped`, `bar`, and `not_taken` (links of the request the video steps could not use).
- `reason` when nothing was found: `exhausted` (every round searched, every video candidate read or dismissed, every shortlisted picture judged), `time_limit`, `blocked` (YouTube could not be used from this machine: its IP was refused, or no certificate list on the machine trusts what the network presents for YouTube, shown as `tls_untrusted`; the shot may succeed from another machine or later) or `incomplete` (you finished early).
- `media.file` is the clip or picture in `~/workspace/shotfinder-out/<shot_id>/`. `alternates` lists the other candidates that passed; those within the wanted number have their file there too (`clip_2.mp4`, `image_3.jpg`). `lanes` gives each lane's own outcome.
- `media.fallback` is set when the clip is smaller than the source could give: the download at full height failed and a lower height, or a cut from the fine section, was used. `media.fallback_reason` says what failed. Report both.
- `rejected` holds up to 40 rejected candidates with the reason of each, those that were looked at first, and with `observation`, what you said the frames showed. A reason ending in `(by metadata)` or `(by title)` means no frame of that video was looked at. `rejected_total`, `rejected_by_metadata` and `rejected_by_title` count all of them.
- `unread` holds the first 10 candidates nobody judged; `unread_total` is how many there were.
- `search.video.youtube_backup` is there when the `youtube` engine gave nothing in a round: whether SerpApi stood in (`used`), why it was needed (`why`), how many searches it cost (`searches`) and how many candidates it gave (`kept`). `search.video.google_backup` says the same for `google videos`, and `search.video.unresponsive_reasons` gives the last reason of every engine that did not answer. `search.video.stock` is there for a shot whose plan allows `stock_video`: per round, whether Pexels was asked (`used`), how many searches and kept clips, or the `reason` it gave nothing. A stock clip in `media` has `engine: pexels`, its page in `page_url` and its maker in `uploader`.
- `search.image.google_images` is there for every image round Google Images was asked in: whether it gave pictures (`used`), how many searches it cost and how many pictures were kept, or the `reason` it gave nothing. On a machine with several SerpApi keys, `key` in these three reports is the place of the key that answered (`2/3`: the second of three); a key that is out of searches, over its hour or refused is set aside by the script and the next one answers.
- A shot that ended on `time_limit` or `blocked` keeps its cache. `shot.py begin --force` starts it again and reuses downloaded metadata and search answers.

## A whole plan

`bash run shot.py plan --plan PLAN.json` lists the open shots, hero shots first, and names `next`; each row carries the shot's `no` in the plan. Do one shot at a time with `shot.py begin --plan PLAN.json --shot-id ID`, finish it, then ask `plan` again. Finished shots are never searched twice.

A plan that was written anew can hold another shot under an id that was worked on before. The scripts notice it by themselves: `plan` counts such a shot as not done (`changed`), and `shot.py begin` answers with `shot_changed` (the `fields` in which the shot differs, what the `earlier` one had come to, and `kept_in`, the folder its result and media are kept in) and starts the shot anew. There is nothing for you to do about it: do not add `--force`, do not use the earlier result, go on with `next`, and name `shot_changed` in your report.

## Updating the skill

- `bash run update.py check` compares the installed commit with the GitHub branch and lists changed files. It changes nothing.
- `bash run update.py apply` tests the new version in a temporary folder, then replaces the installed files, re-runs only the setup a changed file needs, and records the new commit. If a test fails the old version stays. It refuses to run while a shot is open.
- A changed `SKILL.md` is read from the next session on.

## Where things are

- This folder: `SKILL.md`, `skill.yaml`, `config/` (engine groups, blocklist, thresholds and time limits), `scripts/`, `install/`, `tests/`.
- State: `~/workspace/shotfinder-state/` (shot states, caches, `installed_commit`, optional `proxies.txt`, `youtube_cookies/`, `serpapi_key.txt`, `config.local.yml`). Never print the content of these files, and never rename or delete a cookie file yourself: the scripts put a broken one aside as `<name>-error`.
- Results: `~/workspace/shotfinder-out/<shot_id>/result.json` and the media file.
- SearXNG: `~/workspace/searxng-test/`, served at `http://127.0.0.1:8888`.
