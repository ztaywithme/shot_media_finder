#!/usr/bin/env python3
"""Offline tests of the skill. No network, no SearXNG, no ffmpeg needed.

  python tests/selftest.py            run everything in a throw-away state folder
  python tests/selftest.py -k score   only tests whose name contains "score"

update.py apply runs this file from the NEW version before it replaces the installed one.
Exit code 0 when every test passed.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
TMP = pathlib.Path(tempfile.mkdtemp(prefix='smf-selftest-'))
os.environ['SMF_STATE'] = str(TMP / 'state')
os.environ['SMF_OUT'] = str(TMP / 'out')
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / 'install'))

from smflib import common as C              # noqa: E402
from smflib import ff, scoring, searx, storyboard as SB, vtt     # noqa: E402

# SearXNG and SerpApi must never be reached from a test: point them at a closed port, and drop a key of this machine.
# One media per shot unless a test asks for more: the shipped default (three) has a test of its own.
os.environ.pop('SERPAPI_API_KEY', None)
os.environ.pop('PEXELS_API_KEY', None)                # nor Pexels: no key of this machine, and a closed port
# Nor is the SearXNG of this machine ever started or stopped from a test: with this set, only a `searxng.start_cmd`
# that a test writes into its own config is run (smflib.common.searxng_start).
os.environ['SMF_NO_SEARXNG_START'] = '1'
# Nor is Wikimedia: with this set only a stand-in server on this machine is asked under the skill's name
# (smflib/wikimedia.py); an address on Wikimedia's own servers is refused before any request is made.
os.environ['SMF_NO_WIKIMEDIA'] = '1'
# Nor is YouTube asked which player script is current (smflib/ytplayer.py): that address is a closed port too.
(C.state_dir() / 'config.local.yml').write_text('searxng:\n  url: "http://127.0.0.1:9"\nresult:\n  min_media: 1\n'
                                                'video:\n  youtube_backup:\n    url: "http://127.0.0.1:9"\n'
                                                '  google_backup:\n    url: "http://127.0.0.1:9"\n'
                                                '  stock:\n    pexels:\n      url: "http://127.0.0.1:9"\n'
                                                'image:\n  google_images:\n    url: "http://127.0.0.1:9"\n'
                                                'ytdlp:\n  player:\n    base_url: "http://127.0.0.1:9"\n',
                                                encoding='utf-8')

SHOT = {
    'shot_id': 't001_s01', 'narration': 'A blank C-ninety beside a two-door cassette deck in the den.',
    'subject': {'entity': 'Home component stereo with a cassette deck', 'entity_type': 'place',
                'exact_required': False, 'era': '1978-1988'},
    'shot_idea': 'Slow drift past a lamp-lit stereo stack.', 'truth_class': 'representative',
    'allowed_sources': ['youtube_real', 'stock_video', 'archive_scan'], 'dur': 5.5, 'tier': 'standard',
    'hard_constraints': ['Analog-era equipment only'], 'search_hints': ['1980s living room stereo system video',
                                                                        'vintage hi-fi stack cassette deck playing'],
    'identity': {'must_not': ['Smartphones in frame']}, '_audit_sig': 'dropped',
}


def cli(script, *args, stdin=None, env=None):
    p = subprocess.run([sys.executable, str(SCRIPTS / script), *[str(a) for a in args]], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', input=stdin, env=env or os.environ.copy())
    try:
        return p.returncode, json.loads(p.stdout)
    except ValueError:
        return p.returncode, {'_stdout': p.stdout[-600:], '_stderr': p.stderr[-900:]}


def shot_file(shot, name=None):
    p = TMP / f"{name or shot['shot_id']}.json"
    p.write_text(json.dumps(shot), encoding='utf-8')
    return p


def state_of(sid):
    return C.read_json(C.state_dir() / 'shots' / C.safe_name(sid) / 'state.json')


def put_state(sid, d):
    C.write_json(C.state_dir() / 'shots' / C.safe_name(sid) / 'state.json', d)


def close_active():
    (C.state_dir() / 'active.json').unlink(missing_ok=True)


def forget_youtube():
    """What earlier calls taught this state folder about YouTube (the client that answers, a cooldown, cookies and
    proxies that rest, a watch page that could not be fetched): gone, so that every test starts from nothing."""
    for n in ('yt_client.json', 'yt_block.json', 'yt_cookies.json', 'yt_page.json', 'yt_proxies.json', 'yt_player.json'):
        (C.state_dir() / n).unlink(missing_ok=True)


# ------------------------------------------------------------------ pure logic
def test_config_lists():
    cfg = C.config(reload=True)
    sx = cfg['searxng']
    assert (len(sx['images_on']), len(sx['images_off'])) == (13, 23), 'image lists must be 13 on / 23 off'
    assert (len(sx['videos_on']), len(sx['videos_off'])) == (7, 24), 'video lists must be 7 on / 24 off'
    rounds = cfg['video']['rounds']
    assert all('youtube' in g['engines'] for g in rounds), 'rewritten queries must reach YouTube in every round'
    assert 'dailymotion' in sx['videos_off'] and 'dailymotion.com' not in cfg['video']['allowed_hosts'], 'yt-dlp cannot read it'
    names = sx['images_on'] + sx['images_off'] + sx['videos_on'] + sx['videos_off']
    assert len(names) == len(set(names)), 'an engine is listed twice'
    for g in cfg['video']['rounds']:
        assert set(g['engines']) <= set(sx['videos_on']), g
    for name in cfg['image']['order_default'] + cfg['image']['order_archive_first']:
        assert set(cfg['image']['groups'][name]['engines']) <= set(sx['images_on']), name
    assert cfg['searxng']['url'].endswith(':9'), 'config.local.yml override not applied'
    t = cfg['time']
    assert set(t['step_cost_s']) == set(t['step_timeout_s'])


def test_keys_and_lengths():
    k = 'yt:AAAAAAAAAAA'
    for u in ('https://www.youtube.com/watch?v=AAAAAAAAAAA&t=3', 'https://youtu.be/AAAAAAAAAAA',
              'https://www.youtube.com/embed/AAAAAAAAAAA', 'https://m.youtube.com/watch?feature=x&v=AAAAAAAAAAA'):
        assert searx.video_key(u) == (k, 'youtube.com'), u
    assert searx.video_key('https://vimeo.com/123456')[0] == 'url:vimeo.com/123456'
    assert searx.parse_len('1:02:03') == 3723 and searx.parse_len('5:30') == 330 and searx.parse_len(90) == 90
    assert searx.parse_len('n/a') is None and searx.parse_len(None) is None
    assert searx.parse_res('1920 x 1080') == (1920, 1080)
    assert searx.image_key('https://A.example.com/p/x.JPG?w=200') == searx.image_key('https://a.example.com/p/x.JPG?w=900')
    assert searx.image_key('https://a.example.com/img.php?id=1') != searx.image_key('https://a.example.com/img.php?id=2')
    assert searx.host_in('cdn.shutterstock.com', ['shutterstock.com']) and not searx.host_in('notshutterstock.com', ['shutterstock.com'])
    assert searx.excluded('yt:AAAAAAAAAAA', 'u', ['yt:AAAAAAAAAAA@10-20']) and not searx.excluded('yt:B', 'u', ['yt:A'])


def test_search_filter_video():
    yt = [{'engine': 'youtube', 'url': f'https://www.youtube.com/watch?v=VID{n:08d}', 'title': f'stereo {n}', 'length': '5:30'}
          for n in range(10)]
    res = [
        {'engine': 'youtube', 'url': 'https://www.youtube.com/watch?v=AAAAAAAAAAA', 'title': 'Vintage stereo', 'length': '5:30'},
        {'engine': 'google videos', 'url': 'https://youtu.be/AAAAAAAAAAA', 'title': 'same video'},
        {'engine': 'youtube', 'url': 'https://www.youtube.com/shorts/BBBBBBBBBBB', 'title': 'short'},
        {'engine': 'bing videos', 'url': 'https://example.com/v/1', 'title': 'unknown host'},
        {'engine': 'vimeo', 'url': 'https://vimeo.com/1', 'title': 'tiny', 'length': 3},
        {'engine': 'vimeo', 'url': 'https://vimeo.com/2', 'title': 'fine', 'length': 40, 'author': 'Bad Channel'},
        {'engine': 'vimeo', 'url': 'https://vimeo.com/3', 'title': 'has BANNED word', 'length': 40},
        {'engine': 'youtube', 'url': 'https://www.youtube.com/watch?v=CCCCCCCCCCC', 'title': 'excluded one'},
        {'engine': 'dailymotion', 'url': 'https://www.dailymotion.com/video/x1', 'title': 'three hours', 'length': '3:00:00'},
    ] + yt
    bl = {'domains': [], 'youtube_channels': ['bad channel'], 'title_keywords': ['banned']}
    seen = set()
    kept, count, dropped = searx.process(res, 'video', 8, bl, ['yt:CCCCCCCCCCC'], seen,
                                         allowed_hosts=['youtube.com', 'youtu.be', 'vimeo.com', 'dailymotion.com'],
                                         shot_dur=5.5, limits={'max_duration_s': 7200})
    assert count == {'youtube': 8}, count
    assert dropped == {'duplicate': 1, 'vertical_short': 1, 'host_not_allowed': 1, 'too_short': 1, 'blocklist_channel': 1,
                       'blocklist_title': 1, 'excluded_media': 1, 'too_long': 1, 'engine_cap': 3}, dropped
    assert kept[0]['key'] == 'yt:AAAAAAAAAAA' and kept[0]['url'] == 'https://www.youtube.com/watch?v=AAAAAAAAAAA'
    assert kept[0]['length_s'] == 330
    again, _c, d2 = searx.process(res[:1], 'video', 8, bl, [], seen)
    assert not again and d2 == {'duplicate': 1}, 'a second round must not return what the first one kept'


def test_search_filter_image():
    res = [
        {'engine': 'google images', 'img_src': 'https://a.org/p/one.jpg?w=300', 'url': 'https://a.org/page', 'title': 'one',
         'resolution': '1600x1200', 'thumbnail_src': '//t.a.org/one_t.jpg'},
        {'engine': 'bing images', 'img_src': 'https://a.org/p/one.jpg?w=1600', 'url': 'https://b.org/', 'title': 'dup'},
        {'engine': 'bing images', 'img_src': 'https://www.shutterstock.com/x.jpg', 'url': 'https://www.shutterstock.com/p'},
        {'engine': 'bing images', 'img_src': 'https://c.org/y.jpg', 'url': 'https://www.alamy.com/stock-photo'},
        {'engine': 'bing images', 'img_src': '//d.org/z.png', 'url': 'https://d.org/', 'resolution': '300 × 200'},
        {'engine': 'bing images', 'url': 'https://e.org/'},
        {'engine': 'archive.org', 'img_src': 'ia:some_item', 'thumbnail_src': 'https://archive.org/services/img/some_item',
         'url': 'https://archive.org/details/some_item', 'title': 'ia item'},
        {'engine': 'flickr', 'img_src': 'https://live.staticflickr.com/1/2_b.jpg', 'url': 'https://flickr.com/photos/1'},
    ]
    bl = {'domains': ['shutterstock.com', 'alamy.com']}
    kept, count, dropped = searx.process(res, 'image', 15, bl, [], set(), limits={'min_short': 400})
    assert [c['key'] for c in kept] == ['img:a.org/p/one.jpg', 'ia:some_item', 'img:live.staticflickr.com/1/2_b.jpg'], kept
    assert kept[0]['thumbnail_src'] == 'https://t.a.org/one_t.jpg' and kept[0]['declared_w'] == 1600
    assert dropped == {'duplicate': 1, 'blocklist_domain': 2, 'declared_too_small': 1, 'no_img_src': 1}, dropped
    assert count == {'google images': 1, 'archive.org': 1, 'flickr': 1}


def test_blocklist_marketplaces_and_social():
    """Pictures from marketplaces and social networks are dropped before anything is downloaded. The sources the
    skill searches on purpose, and look-alike host names, are not."""
    bl = C.config()['blocklist']
    doms = bl['domains']
    assert len(doms) == len(set(doms)), sorted(d for d in set(doms) if doms.count(d) > 1)
    assert all(isinstance(d, str) and d == d.strip().lower() and '/' not in d and ':' not in d and ' ' not in d for d in doms)
    blocked = ['i.ebayimg.com', 'ebay.com', 'www.ebay.co.uk', 'ebay.com.au', 'i.etsystatic.com', 'm.media-amazon.com',
               'www.amazon.co.jp', 'img.usaudiomart.com', 'img.canuckaudiomart.com', 'media.karousell.com',
               'assets.catawiki.nl', 'di2ponv0v5otw.cloudfront.net', 'down-vn.img.susercontent.com', 'shopee.vn',
               'www.lazada.com.my', 'http2.mlstatic.com', 'sfbay.craigslist.org',
               'lookaside.fbsbx.com', 'scontent-lax3-1.xx.fbcdn.net', 'm.facebook.com', 'www.instagram.com',
               'scontent.cdninstagram.com', 'i.redd.it', 'preview.redd.it', 'old.reddit.com', 'pbs.twimg.com', 'x.com',
               'www.tiktok.com', '64.media.tumblr.com', 'i.imgur.com', 'media.gettyimages.com']
    kept = ['upload.wikimedia.org', 'commons.wikimedia.org', 'archive.org', 'live.staticflickr.com', 'www.flickr.com',
            'i.pinimg.com', 'www.pinterest.com', 'www.loc.gov', 'www.youtube.com', 'i.ytimg.com', 'i.discogs.com',
            'cdn.retrostylemedia.co.uk', 'box.com', 'max.com', 'netflix.com', 'ebay.example.com', 'myebay.de',
            'amazon.science.example.org', 'd111111abcdef8.cloudfront.net', 'ebay']
    wrong = [h for h in blocked if not searx.host_in(h, doms)] + [f'{h} (must stay)' for h in kept if searx.host_in(h, doms)]
    assert not wrong, wrong
    assert searx.host_in('WWW.Example.DE', ['example.*']) and not searx.host_in('example.de', ['', '.*', None])

    res = [
        {'engine': 'bing images', 'img_src': 'https://i.ebayimg.com/images/g/x/s-l1600.jpg', 'url': 'https://www.ebay.com/itm/1'},
        {'engine': 'bing images', 'img_src': 'https://cdn.example.org/pic.jpg', 'url': 'https://www.ebay.de/itm/2'},
        {'engine': 'duckduckgo images', 'img_src': 'https://lookaside.fbsbx.com/lookaside/crawler/media/?media_id=1', 'url': 'https://www.facebook.com/p/1'},
        {'engine': 'duckduckgo images', 'img_src': 'https://preview.redd.it/abc.jpg?width=1080', 'url': 'https://www.reddit.com/r/cassetteculture/1'},
        {'engine': 'flickr', 'img_src': 'https://live.staticflickr.com/5081/5204429862_c.jpg', 'url': 'https://www.flickr.com/photos/1'},
        {'engine': 'pinterest', 'img_src': 'https://i.pinimg.com/736x/59/4e/05/a.jpg', 'url': 'https://www.pinterest.com/pin/1/'},
    ]
    kept_c, count, dropped = searx.process(res, 'image', 15, bl, [], set())
    assert [c['engine'] for c in kept_c] == ['flickr', 'pinterest'] and dropped == {'blocklist_domain': 4}, (count, dropped)


def test_vtt():
    text = ('WEBVTT\nKind: captions\nLanguage: en\n\n00:00:01.000 --> 00:00:04.000\n<c>welcome to the</c> diner\n\n'
            '00:00:04.000 --> 00:00:06.000\nwelcome to the diner\n\n00:01:10.500 --> 00:01:13.000\nthe orange roof of Howard Johnson\n\n'
            '00:01:16.000 --> 00:01:18.000\nHoward Johnson had 28 flavors\n\n01:02:03.000 --> 01:02:05.000\nlate cue\n')
    cues = vtt.parse(text)
    assert cues == [(1, 'welcome to the diner'), (70, 'the orange roof of Howard Johnson'),
                    (76, 'Howard Johnson had 28 flavors'), (3723, 'late cue')], cues
    hits, spans = vtt.match(cues, ['howard johnson', 'roof', 'x'], pad=10, dur=4000)
    assert len(hits) == 2 and spans == [[60.0, 86.0]], (hits, spans)
    assert vtt.compact(cues, 40) == ['0:01 welcome to the diner'] and vtt.fmt_t(3723) == '1:02:03'
    assert vtt.match(cues, ['john'], pad=5)[0] == [], 'a term must match whole words only'


def test_storyboard_math():
    frag = [{'url': f'http://x/{i}'} for i in range(10)]
    fmts = [{'format_id': 'sb2', 'columns': 10, 'rows': 10, 'width': 80, 'height': 45, 'fps': 1.0, 'fragments': frag},
            {'format_id': 'sb1', 'columns': 5, 'rows': 5, 'width': 160, 'height': 90, 'fps': 0.5, 'fragments': frag},
            {'format_id': 'sb0', 'columns': 3, 'rows': 3, 'width': 320, 'height': 180, 'fps': 0.2, 'fragments': frag},
            {'format_id': '18', 'height': 360, 'vcodec': 'avc1'}]
    assert SB.pick(fmts, 6)['format_id'] == 'sb0', 'bigger tiles win when both are dense enough'
    assert SB.pick(fmts, 3)['format_id'] == 'sb1' and SB.pick(fmts, 1) is None
    assert SB.pick(fmts[:1], None) is None, '45 px tiles are never used'
    tiles, step = SB.plan(fmts[2], 200)
    assert step == 5.0 and len(tiles) == 40 and tiles[9] == {'frag': 1, 'col': 0, 'row': 0, 't': 45.0}
    sel, st2 = SB.select(tiles, step, [[50, 70]], 160)
    assert [x['t'] for x in sel] == [50.0, 55.0, 60.0, 65.0, 70.0] and st2 == 5.0
    sel, st3 = SB.select(tiles, step, None, 12)
    assert len(sel) <= 12 and st3 == 20.0


def _j(nf=0.8, fi=0.8, eq=0.7, tf=0.8, ua='representative', **kw):
    return dict({'scores': {'narrative_fidelity': nf, 'factual_integrity': fi, 'editorial_quality': eq,
                            'technical_feasibility': tf}, 'usable_as': ua}, **kw)


def test_scoring():
    cfg = C.config()
    rep, evi, ill = {'truth_class': 'representative'}, {'truth_class': 'evidence'}, {'truth_class': 'illustrative'}
    img = {'lane': 'image'}
    v = scoring.verdict(rep, img, _j(nf=0.65, fi=0.7), cfg)
    assert v['accepted'] and abs(v['score'] - (0.35 * 0.65 + 0.30 * 0.7 + 0.2 * 0.7 + 0.15 * 0.8)) < 1.1e-3, v
    assert not scoring.verdict(rep, img, _j(nf=0.64), cfg)['accepted']
    assert not scoring.verdict(evi, img, _j(fi=0.84, ua='evidence'), cfg)['accepted']
    assert scoring.verdict(evi, img, _j(fi=0.85, nf=0.7, ua='evidence'), cfg)['accepted']
    assert not scoring.verdict(evi, img, _j(fi=0.95, nf=0.9, ua='representative'), cfg)['accepted'], 'usable_as below the need'
    assert scoring.verdict(ill, img, _j(nf=0.6, fi=0.65, ua='illustrative'), cfg)['accepted'], 'no fi floor for illustrative'
    h = scoring.verdict(rep, img, _j(nf=1, fi=1, eq=1, tf=1, hard='wrong era'), cfg)
    assert not h['accepted'] and h['hard_violations'] == ['WRONG_ERA'], h
    base = scoring.verdict(rep, img, _j(), cfg)['score']
    wm = scoring.verdict(rep, img, _j(soft='WATERMARK, burned_in_text'), cfg)
    assert abs(base - wm['score'] - 0.20) < 1.1e-3
    # The total has a floor of its own (scoring.min_total), for every truth_class: the per-score floors look at one
    # score each and the soft codes only move the total. (A car clip with two channel mascots across the frame was
    # accepted at a total of 0.556, nf 0.65 standing exactly on its floor; a deck clip at 0.731 is not touched.)
    assert not wm['accepted'] and wm['reject_reason'] == 'total threshold: score 0.58 < 0.65', wm
    assert scoring.verdict(rep, img, _j(soft='WATERMARK'), cfg)['accepted'], '0.66: one soft code on good scores passes'
    take = dict(in_s=8, out_s=14, source_kind='original', ai_imagery=False)
    car = scoring.verdict(rep, {'lane': 'video', 'max_height': 2160},
                          _j(nf=0.65, fi=0.72, eq=0.45, tf=0.95, soft='WATERMARK', **take), cfg)
    assert car['score'] == 0.556 and not car['accepted'] and car['reject_reason'].startswith('total threshold'), car
    deck = scoring.verdict(rep, {'lane': 'video', 'max_height': 1080},
                           _j(nf=0.68, fi=0.85, eq=0.55, tf=0.85, soft='WEAK_COMPOSITION', **take), cfg)
    assert deck['score'] == 0.731 and deck['accepted'], deck
    weak = scoring.verdict(ill, img, _j(nf=0.6, fi=0.1, ua='illustrative'), cfg)
    assert not weak['accepted'] and weak['reject_reason'].startswith('total threshold'), 'illustrative shots have it too'
    low_nf = scoring.verdict(rep, img, _j(nf=0.5, fi=0.5, eq=0.5, tf=0.5), cfg)
    assert low_nf['reject_reason'].startswith('representative threshold'), 'a score under its own floor is named first'
    no_floor = dict(cfg, scoring=dict(cfg['scoring'], min_total=0))
    assert scoring.verdict(rep, img, _j(soft='WATERMARK, burned_in_text'), no_floor)['accepted'], '0 turns the floor off'
    assert 'INSUFFICIENT_PROVENANCE' in scoring.verdict(evi, img, _j(fi=0.9, ua='evidence', soft='INSUFFICIENT_PROVENANCE'), cfg)['hard_violations']
    off = scoring.verdict(dict(rep, narrative_function='explanation'), img, _j(soft='OFF_INTENT'), cfg)
    assert not off['accepted'] and 'OFF_INTENT_EXPLANATION' in off['hard_violations']
    # videos
    vid = {'lane': 'video', 'max_height': 1080}
    shot = {'truth_class': 'representative', 'dur': 5.5}
    ok = scoring.verdict(shot, vid, _j(in_s=100, out_s=106, source_kind='original', ai_imagery=False), cfg)
    assert ok['accepted'] and ok['usable_s'] == 6.0 and abs(ok['score'] - base) < 1.1e-3
    comp = scoring.verdict(shot, vid, _j(in_s=100, out_s=106, source_kind='compilation'), cfg)
    assert abs(base - comp['score'] - 0.12) < 1.1e-3 and 'SECONDHAND_COMPILATION' in comp['soft_issues']
    assert not scoring.verdict(shot, vid, _j(in_s=100, out_s=106, ai_imagery=True), cfg)['accepted']
    high = dict(nf=0.9, fi=0.9, eq=0.8, tf=0.9)
    ai = scoring.verdict(dict(shot, truth_class='illustrative'), vid,
                         _j(in_s=100, out_s=106, ai_imagery=True, ua='illustrative', **high), cfg)
    assert ai['accepted'] and abs(scoring.verdict(rep, img, _j(**high), cfg)['score'] - ai['score'] - 0.20) < 1.1e-3
    ai = scoring.verdict(dict(shot, truth_class='illustrative'), vid, _j(in_s=100, out_s=106, ai_imagery=True, ua='illustrative'), cfg)
    assert not ai['accepted'] and abs(base - ai['score'] - 0.20) < 1.1e-3, 'the penalty takes ordinary scores under the floor'
    assert 'SHORT_TAKE' in scoring.verdict(shot, vid, _j(in_s=100, out_s=103), cfg)['soft_issues']
    assert not scoring.verdict(shot, vid, _j(in_s=100, out_s=101.5), cfg)['accepted'], 'a 1.5 s take is too short'
    low = scoring.verdict(shot, {'lane': 'video', 'max_height': 480}, _j(in_s=100, out_s=106), cfg)
    assert abs(base - low['score'] - 0.08 * (720 - 480) / 360) < 1.1e-3
    assert not scoring.verdict(shot, {'lane': 'video', 'max_height': 240}, _j(in_s=100, out_s=106), cfg)['accepted']
    soft_img = scoring.verdict(rep, {'lane': 'image', 'eff_short': 540}, _j(), cfg)
    assert abs(base - soft_img['score'] - 0.04) < 1.1e-3 and 'SOFT_UPSCALED_540' in soft_img['soft_issues']
    doc = scoring.verdict(rep, {'lane': 'image', 'is_document': True}, _j(text_readable=False), cfg)
    assert not doc['accepted'] and 'DOCUMENT_TEXT_UNREADABLE' in doc['hard_violations']
    assert scoring.codes('a, B;none,,a') == ['A', 'B']


def test_brief_says_how_strict_the_plan_is():
    """The brief carries the plan's word on the period (`era_level`) and the forms a must-show may take
    (`must_show_any`). A real shot lost its closest video to WRONG_ERA although its plan called the period preferred;
    the three forms its plan accepted never reached the judge."""
    import shot as SH
    import video_subs as VS

    def contract(made, shows):
        return {'capture_date': {'level': made, 'range': '1975-1985', 'why': 'x'},
                'visible_period_compatibility': {'level': shows, 'range': '1975-1985', 'why': 'y'},
                'attribution': {'claims': [], 'why': 'z'}}

    shot = dict(SHOT, evidence_contract=contract('preferred', 'preferred'),
                identity={'must_not': ['DAT shown as the deck'], 'must_show': 'The pause key being released',
                          'must_show_any': ['Finger letting the pause key up', 'Pause lamp going out']})
    b = SH.brief({'shot': shot})
    assert b['era'] == '1978-1988' and b['era_level'] == 'preferred', b
    assert b['must_show'] == 'The pause key being released', b
    assert b['must_show_any'] == ['Finger letting the pause key up', 'Pause lamp going out'], b
    assert b['evidence_contract']['capture_date'] == {'level': 'preferred', 'range': '1975-1985'}, b['evidence_contract']
    # the stricter of the two parts decides: when the picture was made, which period it may show
    for made, shows, want in (('context', 'required', 'required'), ('required', 'context', 'required'),
                              ('context', 'preferred', 'preferred'), ('context', 'context', 'context')):
        assert SH.era_level(dict(SHOT, evidence_contract=contract(made, shows))) == want, (made, shows)
    plain = SH.brief({'shot': SHOT})                    # a shot without a plan's contract: neither key
    assert SH.era_level(SHOT) is None and 'era_level' not in plain and 'must_show_any' not in plain, plain

    # the words video_subs.py looks for by itself: those of the must-show first (a sentence under `identity`, with
    # its forms), then those of the subject
    assert VS.default_terms(shot) == ['pause', 'released', 'finger', 'letting', 'lamp', 'going', 'component', 'stereo',
                                      'cassette', 'deck'], VS.default_terms(shot)
    assert VS.default_terms(dict(SHOT, must_show=['orange roof'], identity={}))[:3] == ['orange', 'roof', 'component']
    assert VS.default_terms(SHOT) == ['component', 'stereo', 'cassette', 'deck'], VS.default_terms(SHOT)


def test_subtitles_of_a_dubbed_video():
    """The subtitles read are the video's own English. A video with dubbed audio tracks lists the captions of every
    dub, translated into English, ahead of its own; YouTube refuses those with HTTP 429, and the first entry used to
    be taken. When the uploader's track cannot be fetched, the automatic one is."""
    import http.server
    import threading
    from smflib import ytdlp as Y
    close_active()
    seen = []
    vtt_text = ('WEBVTT\n\n00:02:44.000 --> 00:02:47.000\nI am going to pause it there\n\n'
                '00:03:00.000 --> 00:03:02.000\nand then let the pause go\n')

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            path, _, query = self.path.partition('?')
            seen.append(self.path)
            code = 200 if path == '/own.vtt' else 429 if 'tlang=' in query else 404
            body = vtt_text.encode() if code == 200 else b''
            self.send_response(code)
            self.send_header('Content-Type', 'text/vtt')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'

        def track(path, lang, into=None):
            return {'ext': 'vtt', 'url': f'{base}/{path}?fmt=vtt&lang={lang}' + (f'&tlang={into}' if into else '')}

        # what yt-dlp lists for a video with dubbed audio: under `en`, the dubs translated into English come first
        dubbed = {'automatic_captions': {
            'en': [{'ext': 'json3', 'url': f'{base}/x.json?lang=ar&tlang=en'}, track('dub.vtt', 'ar', 'en'),
                   track('dub.vtt', 'bn', 'en'), track('own.vtt', 'en')],
            'en-orig': [track('own.vtt', 'en')], 'fr': [track('dub.vtt', 'en', 'fr')]}}
        assert Y.sub_tracks(dubbed) == [(f'{base}/own.vtt?fmt=vtt&lang=en', 'automatic_captions')], Y.sub_tracks(dubbed)
        both = dict(dubbed, subtitles={'en-US': [track('gone.vtt', 'en-US')]})
        assert [kind for _url, kind in Y.sub_tracks(both)] == ['subtitles', 'automatic_captions'], "the uploader's first"
        only_translated = {'automatic_captions': {'en': [track('dub.vtt', 'ar', 'en'), track('dub.vtt', 'bn', 'en')]}}
        assert Y.sub_tracks(only_translated) == [(f'{base}/dub.vtt?fmt=vtt&lang=ar&tlang=en', 'automatic_captions')]
        assert Y.sub_track({}) == (None, None) and Y.sub_track(both)[1] == 'subtitles'

        sid = 't_subs'
        cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['youtube_real'])))
        st = state_of(sid)
        for cid, info in (('v01', dubbed), ('v02', both), ('v03', only_translated)):
            key = f'yt:SUBSTRACK{cid}'
            st['cands'][cid] = {'cand_id': cid, 'lane': 'video', 'state': 'meta', 'key': key, 'round': 1,
                                'engine': 'youtube', 'title': 'how to record on a cassette deck',
                                'url': f'https://www.youtube.com/watch?v=SUBSTRACK{cid}', 'duration_s': 369}
            C.write_json(Y.info_path(key), dict(info, id=cid, duration=369))
        st['lanes']['video'].update(started=True, rounds_done=1, rounds_total=2)
        put_state(sid, st)

        rc, j = cli('video_subs.py', '--cand', 'v01', '--terms', 'pause')
        assert rc == 0 and j['subtitles'] == 'auto' and len(j['hits']) == 2, j
        assert j['spans'] == [{'a': 154.0, 'b': 190.0, 'label': '2:34-3:10'}], j['spans']
        assert seen == ['/own.vtt?fmt=vtt&lang=en'], f'a translated track was asked for: {seen}'
        del seen[:]
        rc, j = cli('video_subs.py', '--cand', 'v02', '--terms', 'pause')     # the uploader's track is gone
        assert rc == 0 and j['subtitles'] == 'auto' and len(j['hits']) == 2, j
        assert [p.partition('?')[0] for p in seen] == ['/gone.vtt', '/own.vtt'], seen
        rc, j = cli('video_subs.py', '--cand', 'v03', '--terms', 'pause')     # nothing but a translation, refused
        assert rc == 0 and (j['subtitles'], j['detail'], j['tracks_tried']) == ('unavailable', 'HTTP 429', 1), j
        notes = [x['note'] for x in state_of(sid)['steps'] if x['step'] == 'video_subs']
        assert notes == ['2 hits', '2 hits', 'subtitles unavailable: HTTP 429'], notes   # the step says which error
    finally:
        srv.shutdown()
        close_active()


def test_one_stretch_of_film_serves_one_shot_of_a_plan():
    """A shot opened from a plan knows what the plan's other shots already chose on this machine: a take that
    overlaps the clip of another shot is refused (another take of the same video is not), and so is a picture
    another shot has. Two shots of one unit, ten seconds apart in a film, had got clips that shared 1.2 s."""
    import http.server
    import io
    import threading
    from PIL import Image
    from smflib import shotstate as SS
    close_active()
    a, b, c, d = 'reuse_a', 'reuse_b', 'reuse_c', 'reuse_d'
    plan = {'beats': [{'units': [
        {'unit_id': 'u1', 'shots': [dict(SHOT, shot_id=a), dict(SHOT, shot_id=b, allowed_sources=['youtube_real', 'archive_scan']),
                                    dict(SHOT, shot_id=c)]},
        {'unit_id': 'u2', 'shots': [dict(SHOT, shot_id=d), dict(SHOT, shot_id='reuse_e'), dict(SHOT, shot_id='reuse_f')]}]}]}
    plan_file = TMP / 'reuse_plan.json'
    plan_file.write_text(json.dumps(plan), encoding='utf-8')
    video = 'https://www.youtube.com/watch?v=AAAAAAAAAAA'

    def clip(t0, t1, vid='AAAAAAAAAAA'):
        return {'kind': 'video', 'key': f'yt:{vid}@{t0}-{t1}', 'in_s': t0, 'out_s': t1, 'title': 'Deck demo',
                'source_url': f'https://www.youtube.com/watch?v={vid}'}

    # what the other shots of the plan ended with; an alternate beyond the wanted number was not chosen
    results = {a: {'status': 'video', 'wanted': 1, 'media': clip(87.5, 93.2), 'alternates': [clip(200.0, 206.0)]},
               c: {'status': 'image', 'wanted': 1, 'media': {'kind': 'image', 'key': 'img:ffffffffffffffff', 'title': 'Den',
                                                             'source_url': 'https://a.org/one.jpg'}},
               d: {'status': 'video', 'wanted': 1, 'media': clip(300.0, 306.0, 'FULLVIDEO01')},     # two shots have
               'reuse_e': {'status': 'video', 'wanted': 1, 'media': clip(10.0, 16.0, 'FULLVIDEO01')},  # this video
               'reuse_f': {'status': 'not_found', 'wanted': 1, 'media': None},
               b: {'status': 'video', 'wanted': 1, 'media': clip(95.0, 99.0)}}     # this shot's own earlier result
    for sid, r in results.items():
        C.write_json(SS.shot_dir(sid) / 'result.json', dict(r, shot_id=sid))

    jpeg = io.BytesIO()
    Image.new('RGB', (64, 48), (120, 80, 40)).save(jpeg, 'JPEG')

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'image/jpeg')
            self.send_header('Content-Length', str(len(jpeg.getvalue())))
            self.end_headers()
            self.wfile.write(jpeg.getvalue())

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        rc, j = cli('shot.py', 'begin', '--plan', plan_file, '--shot-id', b, '--min-media', 1)
        assert rc == 0 and j['lanes'] == ['video', 'image'] and j['media_of_other_shots'] == 4, j
        # the brief names those of the shot's own unit; the scripts check all of them
        assert j['brief']['used_by_other_shots'] == [
            {'shot_id': a, 'kind': 'video', 'title': 'Deck demo', 'url': video, 'in_s': 87.5, 'out_s': 93.2},
            {'shot_id': c, 'kind': 'image', 'title': 'Den', 'url': 'https://a.org/one.jpg'}], j['brief']

        pic = TMP / 'reuse.jpg'
        pic.write_bytes(b'1' * 20000)
        st = state_of(b)
        fine = [{'t0': 80.0, 't1': 110.0, 'cuts': [], 'takes': [[80, 110, 30]], 'file': str(pic)}]

        def image(cid, url, dhash, state='full'):
            return {'cand_id': cid, 'lane': 'image', 'state': state, 'key': f'img:{cid}', 'file': str(pic), 'url': url,
                    'img_src': url, 'thumbnail_src': f'{base}/{cid}.jpg', 'page_url': 'https://b.org/page', 'title': cid,
                    'host': 'b.org', 'engine': 'bing images', 'round': 1, 'width': 1600, 'height': 1200, 'eff_short': 1200,
                    'dhash': dhash}

        st['cands'] = {
            'v01': {'cand_id': 'v01', 'lane': 'video', 'state': 'fine', 'key': 'yt:AAAAAAAAAAA', 'max_height': 1080,
                    'url': video, 'title': 'Deck demo', 'duration_s': 600, 'coarse': {'mode': 'storyboard'}, 'fine': fine},
            'v02': {'cand_id': 'v02', 'lane': 'video', 'state': 'coarse', 'key': 'yt:AAAAAAAAAAA', 'duration_s': 600,
                    'url': video, 'title': 'Deck demo', 'coarse': {'mode': 'storyboard'}},
            'v03': {'cand_id': 'v03', 'lane': 'video', 'state': 'new', 'key': 'yt:FULLVIDEO01', 'title': 'Deck demo',
                    'url': 'https://www.youtube.com/watch?v=FULLVIDEO01'},
            'v04': {'cand_id': 'v04', 'lane': 'video', 'state': 'fine', 'key': 'yt:FULLVIDEO01', 'max_height': 1080,
                    'url': 'https://www.youtube.com/watch?v=FULLVIDEO01', 'title': 'Deck demo', 'duration_s': 600,
                    'coarse': {'mode': 'storyboard'}, 'fine': fine},
            'i01': image('i01', 'https://b.org/same-picture.jpg', 0xfffffffffffffffe),     # one bit from the used one
            'i02': image('i02', 'https://a.org/one.jpg', 0x00ff00ff00ff00ff),              # its very address
            'i03': image('i03', 'https://b.org/other.jpg', 0x0f0f0f0f0f0f0f0f),
            'i10': image('i10', 'https://a.org/one.jpg', None, state='new'),
            'i11': image('i11', 'https://b.org/new.jpg', None, state='new')}
        st['lanes']['video'].update(started=True, rounds_done=1, rounds_total=2)
        st['lanes']['image'].update(started=True, rounds_done=1, rounds_total=3)
        put_state(b, st)

        rc, j = cli('shot.py', 'judge', '--cand', 'v02', '--stage', 'coarse', '--windows', '85-100')
        assert rc == 0 and j['used_in_other_shots'] == [{'shot_id': a, 'in_s': 87.5, 'out_s': 93.2}], j
        assert 'outside' in j['note'], j
        final = ['--stage', 'final', '--nf', .8, '--fi', .8, '--eq', .7, '--tf', .8, '--usable-as', 'representative',
                 '--source-kind', 'original', '--ai-imagery', 'no', '--obs', 'two wells turning']
        rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--in', 92, '--out', 100.5, *final)
        assert rc == 1 and j['error'] == 'take_used_in_another_shot', j
        assert j['used'] == [{'shot_id': a, 'in_s': 87.5, 'out_s': 93.2}], j
        assert state_of(b)['cands']['v01']['state'] == 'fine', 'a refused take leaves the candidate as it was'
        rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--in', 93.3, '--out', 100.5, *final)   # the same video, later
        assert rc == 0 and j['verdict']['accepted'], j

        # One source video serves two shots of a plan at most (video.max_shots_per_source). Three shots within 37 s
        # of a film had taken 21 s of one 113-second video, none of it overlapping.
        s = SS.load(b, tick=False)
        assert s.cfg['video']['max_shots_per_source'] == 2
        assert s.source_full('yt:FULLVIDEO01') == [d, 'reuse_e'] and s.source_full('yt:AAAAAAAAAAA') == []
        kept, dropped = s.without_used_up([{'key': 'yt:FULLVIDEO01'}, {'key': 'yt:AAAAAAAAAAA'}, {'key': 'yt:NEWVIDEO001'}])
        assert dropped == 1 and [x['key'] for x in kept] == ['yt:AAAAAAAAAAA', 'yt:NEWVIDEO001'], 'the search drops it'
        rc, j = cli('video_meta.py', '--cand', 'v03')     # one that is in the state already is not read: no call is made
        assert rc == 0 and j['videos'] == [{'id': 'v03', 'rejected': 'source_used_in_2_shots',
                                            'used_in_shots': [d, 'reuse_e']}], j
        rc, j = cli('shot.py', 'judge', '--cand', 'v04', '--in', 100, '--out', 106, *final)
        assert rc == 1 and (j['error'], j['shots']) == ('source_used_in_other_shots', [d, 'reuse_e']), j
        steps = [x['note'] for x in state_of(b)['steps'] if x['step'] == 'video_meta']
        assert steps == ['0 read, 1 used up by other shots'], steps

        rc, j = cli('image_thumbs.py')                    # a picture another shot has is not laid out again
        assert rc == 0 and (j['thumbnails'], j['used_in_other_shots']) == (1, 1) and j['candidates'][0]['id'] == 'i11', j
        assert state_of(b)['cands']['i10']['reject_reason'] == f'used_in_shot:{c}'
        full = ['--stage', 'full', '--nf', .9, '--fi', .9, '--eq', .8, '--tf', .9, '--usable-as', 'representative',
                '--crop169', 'yes', '--ai-imagery', 'no', '--obs', 'a den']
        for cid in ('i01', 'i02'):
            rc, j = cli('shot.py', 'judge', '--cand', cid, *full)
            assert rc == 1 and (j['error'], j['shot_id']) == ('picture_used_in_another_shot', c), (cid, j)
            assert state_of(b)['cands'][cid]['reject_reason'] == f'used_in_shot:{c}', cid
        rc, j = cli('shot.py', 'judge', '--cand', 'i03', *full)
        assert rc == 0 and j['verdict']['accepted'], j

        # a shot that comes as a file belongs to no plan: nothing is known about other shots
        cli('shot.py', 'finish', '--force')
        rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='reuse_alone')))
        assert rc == 0 and j['media_of_other_shots'] is None and 'used_by_other_shots' not in j['brief'], j
    finally:
        srv.shutdown()
        close_active()


def test_takes():
    assert ff.takes(100, 140, [120.0, 99.0, 150.0]) == [[100, 120.0, 20.0], [120.0, 140, 20.0]]
    assert ff.takes(0, 10, []) == [[0, 10, 10]]


# ------------------------------------------------------------------ shot.py through the command line
def test_shot_flow():
    close_active()
    f = shot_file(SHOT)
    rc, j = cli('shot.py', 'begin', '--shot', f)
    assert rc == 0 and j['ok'] and j['lanes'] == ['video', 'image'] and j['clock']['limit_s'] == 480, j
    assert j['clock']['video_remaining_s'] <= 300 and j['next'] == 'search.py --lane video'
    assert j['brief']['must_not'] == ['Smartphones in frame'] and j['brief']['dur_s'] == 5.5
    st = state_of('t001_s01')
    assert '_audit_sig' not in st['shot'], 'bookkeeping fields of the plan are not kept'
    rc, j = cli('shot.py', 'begin', '--shot', f)
    assert rc == 0 and j['resumed'] is True
    rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='t001_s02')))
    assert rc == 5 and j['error'] == 'busy' and j['active_shot'] == 't001_s01', j

    # candidates as the video and image scripts would leave them
    clip = TMP / 'fake_clip.mp4'
    clip.write_bytes(b'0' * 20000)
    pic = TMP / 'fake.jpg'
    pic.write_bytes(b'1' * 20000)
    st = state_of('t001_s01')
    st['cands'] = {
        'v01': {'cand_id': 'v01', 'lane': 'video', 'state': 'fine', 'key': 'yt:AAAAAAAAAAA', 'max_height': 1080,
                'url': 'https://www.youtube.com/watch?v=AAAAAAAAAAA', 'title': 'Stereo', 'duration_s': 600,
                'fine': [{'t0': 100.0, 't1': 140.0, 'cuts': [120.0], 'takes': [[100, 120, 20], [120, 140, 20]], 'file': str(clip)}]},
        'v02': {'cand_id': 'v02', 'lane': 'video', 'state': 'coarse', 'key': 'yt:BBBBBBBBBBB', 'duration_s': 300,
                'url': 'https://www.youtube.com/watch?v=BBBBBBBBBBB', 'title': 'Other'},
        'i01': {'cand_id': 'i01', 'lane': 'image', 'state': 'full', 'key': 'img:a.org/one.jpg', 'file': str(pic),
                'url': 'https://a.org/one.jpg', 'title': 'Den', 'width': 1600, 'height': 1200, 'eff_short': 1200, 'dhash': 255},
        'i02': {'cand_id': 'i02', 'lane': 'image', 'state': 'blocked', 'key': 'img:a.org/two.jpg',
                'reject_reason': 'NATIVE_RESOLUTION_TOO_LOW:300x200:min_short=400'},
    }
    st['lanes']['video'].update(started=True, rounds_done=1, rounds_total=2)
    st['lanes']['image'].update(started=True, rounds_done=1, rounds_total=3)
    put_state('t001_s01', st)

    rc, j = cli('shot.py', 'judge', '--cand', 'v02', '--stage', 'coarse', '--windows', '1:00-1:20,250-400,10-12,20-30')
    assert rc == 0 and j['windows'] == [[60.0, 80.0], [250.0, 295.0], [10.0, 12.0]], j   # 45 s cap, 3 windows at most
    rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--stage', 'final', '--in', 118, '--out', 124, '--nf', .8, '--fi', .8,
                '--eq', .7, '--tf', .8, '--usable-as', 'representative')
    assert rc == 1 and j['error'] == 'cut_inside_take', j
    rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--stage', 'final', '--in', 90, '--out', 104, '--usable-as', 'representative')
    assert rc == 1 and j['error'] == 'in_out_outside_fine_sections', j
    rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--stage', 'final', '--in', 105, '--out', 112, '--nf', .8, '--fi', .8,
                '--eq', .7, '--tf', .8, '--usable-as', 'representative', '--source-kind', 'original', '--ai-imagery', 'no',
                '--obs', 'walnut stereo stack')
    assert rc == 0 and j['verdict']['accepted'] and j['next'].startswith('video_clip.py'), j
    assert state_of('t001_s01')['cands']['v01']['state'] == 'accepted'
    rc, j = cli('shot.py', 'judge', '--cand', 'i02', '--stage', 'full', '--nf', 1, '--fi', 1, '--eq', 1, '--tf', 1,
                '--usable-as', 'evidence')
    assert rc == 1 and j['error'] == 'candidate_blocked', 'a picture that failed a measured gate cannot be judged back in'
    rc, j = cli('shot.py', 'judge', '--cand', 'i01', '--stage', 'full', '--nf', .9, '--fi', .9, '--eq', .8, '--tf', .9,
                '--usable-as', 'representative', '--crop169', 'yes', '--ai-imagery', 'no', '--obs', 'a den with a hi-fi rack')
    assert rc == 0 and j['verdict']['accepted'] and j['stop_lane'] is True, j

    rc, j = cli('shot.py', 'finish')
    r = j['result']
    assert rc == 0 and r['status'] == 'image' and r['reason'] is None, r
    assert r['lanes'] == {'video': 'incomplete', 'image': 'found'}, r['lanes']      # v01 was accepted but has no clip
    assert pathlib.Path(r['media']['file']).read_bytes() == pic.read_bytes() and r['media']['key'] == 'img:00000000000000ff'
    assert (C.out_dir() / 't001_s01' / 'result.json').exists()
    assert any(x['cand_id'] == 'i02' for x in r['rejected']) and any(x['cand_id'] == 'v01' for x in r['unread'])
    assert cli('shot.py', 'finish', '--shot-id', 't001_s01')[1].get('cached') is True
    assert cli('shot.py', 'begin', '--shot', f)[1].get('cached') is True
    assert C.read_json(C.state_dir() / 'active.json') is None, 'finish must free the machine for the next shot'


def test_video_read_cut_off_by_the_clock_stays_unread():
    """On a Muse machine six videos were named in one video_meta.py call. YouTube reads are ytdlp.pace_s apart, the
    step's time ended inside the sixth, and that video was rejected for good as "metadata_failed: timeout" although
    YouTube had said nothing about it. A video the step has no time for is not started and stays unread; one that
    times out stays unread once and is rejected the second time."""
    import yaml
    fakes, st_dir = ROOT / 'tests' / 'fakes', TMP / 'state_meta_clock'
    st_dir.mkdir()

    def local(pace, step_s):
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': 'http://127.0.0.1:9'}, 'ytdlp': {'pace_s': pace}, 'result': {'min_media': 1},
            'time': {'step_timeout_s': {'video_meta': step_s}},
            'tools': {'ytdlp': [sys.executable, str(fakes / 'fake_ytdlp.py')]}}), encoding='utf-8')

    env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_meta_clock'), SMF_FAKE_BASE='http://127.0.0.1:9',
               SMF_FAKE_SLOW='30')
    for k in ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_NEEDS_LOGIN', 'SMF_FAKE_PAGE', 'SMF_FAKE_LOG'):
        env.pop(k, None)
    sid = 'clock_s01'
    local(5, 14)
    assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['youtube_real'])), env=env)[1]['lanes'] == ['video']
    state = st_dir / 'shots' / sid / 'state.json'
    d = C.read_json(state)
    ids = {'v01': 'GOODVIDEO01', 'v02': 'GOODVIDEO02', 'v03': 'GOODVIDEO03', 'v04': 'SLOWVIDEO04'}
    for cid, vid in ids.items():
        d['cands'][cid] = {'cand_id': cid, 'lane': 'video', 'state': 'new', 'title': cid, 'key': f'yt:{vid}',
                           'url': f'https://www.youtube.com/watch?v={vid}'}
    d['lanes']['video'].update(order=list(ids), started=True)
    C.write_json(state, d)

    def states():
        return {cid: c['state'] for cid, c in C.read_json(state)['cands'].items()}

    # 14 s for the step, a read needs the 5 s between two YouTube calls and the call itself: two are read, the third
    # is not started and stays unread
    rc, j = cli('video_meta.py', '--cand', 'v01', 'v02', 'v03', env=env)
    assert rc == 0 and [v.get('skipped') is None for v in j['videos']] == [True, True, False], j
    assert j['videos'][2]['skipped'].startswith('no time left in this step') and j['unread'] == ['v03'], j
    assert j['videos_read_so_far'] == 2 and j['next'].endswith('Still unread: video_meta.py --cand v03'), j
    assert states() == {'v01': 'meta', 'v02': 'meta', 'v03': 'new', 'v04': 'new'}, states()
    assert C.read_json(state)['steps'][-1]['note'] == '2 read, 1 left unread'

    # a read that the clock cuts off says nothing about the video: unread the first time, rejected the second
    local(0, 9)
    rc, j = cli('video_meta.py', '--cand', 'v04', env=env)
    assert rc == 0 and j['videos'][0]['skipped'].startswith('timed out') and j['unread'] == ['v04'], j
    assert states()['v04'] == 'new'
    rc, j = cli('video_meta.py', '--cand', 'v04', env=env)
    assert rc == 0 and j['videos'][0]['error'] == 'metadata_failed' and j['videos'][0]['detail'] == 'timeout' and j['unread'] is None, j
    assert states()['v04'] == 'rejected'
    rc, j = cli('video_meta.py', '--cand', 'v03', env=env)                  # the one left unread is read like any other
    assert rc == 0 and j['videos'][0]['max_height'] == 1080 and states()['v03'] == 'meta', j


def test_video_wins_over_image():
    close_active()
    sid = 't002_s01'
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid)))
    st = state_of(sid)
    clip = TMP / 'clip2.mp4'
    clip.write_bytes(b'2' * 20000)
    v = {'accepted': True, 'score': 0.7, 'in_s': 10.0, 'out_s': 16.0, 'usable_as': 'representative'}
    st['cands'] = {
        'v01': {'cand_id': 'v01', 'lane': 'video', 'state': 'ready', 'key': 'yt:AAAAAAAAAAA', 'file': str(clip), 'verdict': v,
                'url': 'https://www.youtube.com/watch?v=AAAAAAAAAAA'},
        'v02': {'cand_id': 'v02', 'lane': 'video', 'state': 'ready', 'key': 'yt:CCCCCCCCCCC', 'file': str(clip),
                'verdict': dict(v, score=0.9), 'url': 'https://www.youtube.com/watch?v=CCCCCCCCCCC'},
        'i01': {'cand_id': 'i01', 'lane': 'image', 'state': 'ready', 'key': 'img:x', 'file': str(clip), 'dhash': 1,
                'verdict': {'accepted': True, 'score': 0.99}},
    }
    st['exclude_media'] = ['yt:CCCCCCCCCCC']
    put_state(sid, st)
    r = cli('shot.py', 'finish')[1]['result']
    assert r['status'] == 'video' and r['media']['cand_id'] == 'v01', 'a ready video wins over a better-scored image; excluded media is never picked'
    assert r['media']['key'] == 'yt:AAAAAAAAAAA@10.0-16.0' and [a['cand_id'] for a in r['alternates']] == ['i01']


def test_limits_skip_and_refusals():
    close_active()
    cfg = C.config()
    from smflib import shotstate as SS
    assert SS.limits_for('hero', ['video', 'image'], cfg) == (720.0, 420.0)
    assert SS.limits_for('standard', ['image'], cfg) == (180.0, 0.0)
    assert SS.limits_for('standard', ['video'], cfg) == (300.0, 300.0)
    assert SS.limits_for('standard', ['video', 'image'], cfg, 960) == (960.0, 600.0), 'a custom limit scales the video share'
    # a shot with nothing to search
    rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='t003_ai', allowed_sources=['ai_image', 'treatment_render'])))
    assert rc == 0 and j['result']['status'] == 'skipped' and C.read_json(C.state_dir() / 'active.json') is None, j
    assert j['answer'] == {'shot_id': 't003_ai', 'found': False, 'status': 'skipped', 'wanted': 1, 'count': 0,
                           'complete': False, 'stopped_by': 'no_searchable_source', 'reason': 'no_searchable_source',
                           'media': []}, j
    # envelope input, image lane only
    env = {'shot': dict(SHOT, shot_id='t003_s02', allowed_sources=['press_photo']), 'time_limit_s': 200,
           'unit_context': {'must_avoid': ['cash']}, 'exclude_media': ['https://a.org/x.jpg']}
    rc, j = cli('shot.py', 'begin', '--shot', '-', stdin=json.dumps(env))
    assert rc == 0 and j['lanes'] == ['image'] and j['clock']['limit_s'] == 200 and j['brief']['unit_must_avoid'] == ['cash'], j
    assert cli('search.py', '--lane', 'video')[1]['error'] == 'lane_not_allowed'
    # SearXNG down: an error, not a finished round
    rc, j = cli('search.py', '--lane', 'image')
    assert rc == 1 and j['error'] == 'searxng_down', j
    assert state_of('t003_s02')['lanes']['image']['rounds_done'] == 0
    # step lock: a step that is still running blocks the next one
    st = state_of('t003_s02')
    st['running'] = {'step': 'image_full', 'lane': 'image', 'pid': os.getpid(), 'started': time.time(), 'timeout_s': 60}
    put_state('t003_s02', st)
    rc, j = cli('search.py', '--lane', 'image')
    assert rc == 3 and j['error'] == 'step_running', j
    assert cli('shot.py', 'finish')[0] == 3
    # a dead step frees the lock
    st['running']['pid'] = 2 ** 22 + 12345
    put_state('t003_s02', st)
    assert cli('search.py', '--lane', 'image')[1]['error'] == 'searxng_down'
    # out of time: the step is refused, finish says time_limit
    st = state_of('t003_s02')
    st['used_s'] = 195.0
    st['last_event'] = time.time()
    put_state('t003_s02', st)
    rc, j = cli('search.py', '--lane', 'image')
    assert rc == 4 and j['error'] == 'no_time' and 'finish' in j['hint'], j
    r = cli('shot.py', 'finish')[1]['result']
    assert (r['status'], r['reason'], r['time']['stopped_by']) == ('not_found', 'time_limit', 'time_limit'), r
    # every round searched and nothing left to judge: exhausted
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='t003_s03', allowed_sources=['commons'])))
    st = state_of('t003_s03')
    st['lanes']['image'].update(started=True, rounds_done=3, rounds_total=3)
    put_state('t003_s03', st)
    r = cli('shot.py', 'finish')[1]['result']
    assert (r['status'], r['reason']) == ('not_found', 'exhausted'), r
    # YouTube blocked and no picture: blocked
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='t003_s04', allowed_sources=['youtube_real'])))
    st = state_of('t003_s04')
    st['lanes']['video'].update(started=True, rounds_done=1, rounds_total=2, blocked=True)
    st['cands'] = {'v01': {'cand_id': 'v01', 'lane': 'video', 'state': 'source_blocked', 'key': 'yt:A', 'reject_reason': 'YOUTUBE_BLOCKED'}}
    put_state('t003_s04', st)
    r = cli('shot.py', 'finish')[1]['result']
    assert (r['status'], r['reason'], r['lanes']['video']) == ('not_found', 'blocked', 'blocked'), r


def test_clock_counts_work_not_downtime():
    close_active()
    sid = 't004_s01'
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid)))
    st = state_of(sid)
    st['used_s'] = 50.0
    st['last_event'] = time.time() - 3600          # the VM was away for an hour
    put_state(sid, st)
    used = cli('shot.py', 'status')[1]['clock']['used_s']
    assert 170 <= used <= 175, f'an hour of downtime must cost max_gap_s (120), got {used}'
    st = state_of(sid)
    st['last_event'] = time.time() - 30            # 30 s of reading sheets between two commands
    put_state(sid, st)
    used2 = cli('shot.py', 'status')[1]['clock']['used_s']
    assert 29 <= used2 - used <= 33, used2 - used
    cli('shot.py', 'finish', '--force')


def test_pictures_made_by_ai_and_thumbnails_of_videos():
    """The first choice of a real hero shot was a picture made by an AI generator, the thumbnail of a YouTube video:
    the judge had noted the generator's mark and nothing had asked what it was. Now the judgement of every picture
    says whether it is AI imagery, the plan's own word (`ai_allowed`) decides what follows from it, and the thumbnail
    of a video is not offered in the image lane."""
    from smflib import serpapi
    close_active()
    cfg = C.config()
    img, high = {'lane': 'image'}, dict(nf=0.9, fi=0.9, eq=0.8, tf=0.9)
    plain = scoring.verdict({'truth_class': 'illustrative'}, img, _j(**high), cfg)['score']

    def made_by_ai(shot):
        return scoring.verdict(shot, img, _j(ai_imagery=True, **high), cfg)
    # the plan forbids it: rejected whatever the truth class
    for need in ('illustrative', 'symbolic', 'representative', 'evidence'):
        v = made_by_ai({'truth_class': need, 'ai_allowed': False})
        assert not v['accepted'] and 'AI_IMAGERY_SOURCE' in v['hard_violations'], (need, v)
    # the plan allows it: it stands with the penalty, for a representative shot too, so that a real picture wins
    for need in ('illustrative', 'representative'):
        v = made_by_ai({'truth_class': need, 'ai_allowed': True})
        assert v['accepted'] and 'AI_IMAGERY_SOURCE' in v['soft_issues'] and abs(plain - v['score'] - 0.20) < 1.1e-3, (need, v)
    # a plan that does not say is read by the truth class, as before
    assert not made_by_ai({'truth_class': 'representative'})['accepted'] and made_by_ai({'truth_class': 'illustrative'})['accepted']
    real = scoring.verdict({'truth_class': 'illustrative', 'ai_allowed': False}, img, _j(ai_imagery=False, **high), cfg)
    assert real['accepted'] and abs(real['score'] - plain) < 1e-9, "a picture that is not AI imagery is not touched by the plan's word"

    # ---- the judge says it for every picture it scores; the brief carries the plan's word
    def open_shot(sid, allowed):
        shot = dict(SHOT, shot_id=sid, truth_class='illustrative', allowed_sources=['stock_photo'], ai_allowed=allowed)
        rc, j = cli('shot.py', 'begin', '--shot', shot_file(shot))
        assert rc == 0 and j['brief']['ai_allowed'] is allowed and state_of(sid)['shot']['ai_allowed'] is allowed, j
        f = TMP / f'{sid}.bin'
        f.write_bytes(b'x' * 5000)
        st = state_of(sid)
        for n in (1, 2, 3):
            st['cands'][f'i0{n}'] = {'cand_id': f'i0{n}', 'lane': 'image', 'state': 'full', 'file': str(f), 'title': f'Shop {n}',
                                     'engine': 'bing images', 'url': f'https://example.org/{sid}/{n}.jpg',
                                     'key': f'img:{n:016x}', 'dhash': n << 20, 'eff_short': 1200}
        put_state(sid, st)

    score = ['--stage', 'full', '--nf', .9, '--fi', .9, '--eq', .8, '--tf', .9, '--usable-as', 'illustrative', '--obs', 'a hi-fi shop']
    open_shot('ai_s01', False)
    rc, j = cli('shot.py', 'judge', '--cand', 'i01', *score)
    assert rc == 1 and j['error'] == 'ai_imagery_unanswered' and j['ai_allowed'] is False and '--ai-imagery yes' in j['hint'], j
    assert 'four-pointed star' in j['hint'] and state_of('ai_s01')['cands']['i01']['state'] == 'full', 'nothing is decided yet'
    rc, j = cli('shot.py', 'judge', '--cand', 'i01', *score, '--ai-imagery', 'maybe')
    assert rc == 1 and j['error'] == 'ai_imagery_unanswered' and j['said'] == 'maybe', j
    rc, j = cli('shot.py', 'judge', '--cand', 'i01', *score, '--ai-imagery', 'yes')
    assert rc == 0 and not j['verdict']['accepted'] and j['verdict']['hard_violations'] == ['AI_IMAGERY_SOURCE'], j
    rc, j = cli('shot.py', 'judge', '--cand', 'i02', *score, '--ai-imagery', 'no')
    assert rc == 0 and j['verdict']['accepted'] and j['verdict']['ai_imagery'] is False, j
    rc, j = cli('shot.py', 'judge', '--cand', 'i03', *score, '--hard', 'WRONG_SUBJECT')
    assert rc == 0 and not j['verdict']['accepted'], 'a judgement that names a hard code rejects without the answer'
    fin = cli('shot.py', 'finish', '--force')[1]
    assert fin['answer']['media'][0]['cand_id'] == 'i02' and fin['answer']['count'] == 1, fin['answer']
    open_shot('ai_s02', True)
    rc, j = cli('shot.py', 'judge', '--cand', 'i01', *score, '--ai-imagery', 'yes')
    assert rc == 0 and j['verdict']['accepted'] and j['verdict']['soft_issues'] == ['AI_IMAGERY_SOURCE'], j
    assert abs(j['verdict']['score'] - (plain - 0.20)) < 1.1e-3 and j['stop_lane'] is False, 'it stands, and the shot looks on'
    assert cli('shot.py', 'finish', '--force')[0] == 0

    # ---- the thumbnail of a video is not a picture for a shot
    hosts = cfg['image']['video_thumbnail_hosts']
    assert hosts == ['ytimg.com', 'youtube.com', 'youtu.be'], hosts
    rows = [{'engine': 'bing images', 'title': 'Shop tour', 'resolution': '1280 x 720',
             'img_src': 'https://i.ytimg.com/vi/AAAAAAAAAAA/maxresdefault.jpg', 'url': 'https://www.youtube.com/watch?v=AAAAAAAAAAA'},
            {'engine': 'bing images', 'title': 'Shop tour, copied', 'img_src': 'https://example.org/copy.jpg',
             'url': 'https://youtu.be/BBBBBBBBBBB'},
            {'engine': 'bing images', 'title': 'A shop', 'img_src': 'https://example.org/shop.jpg', 'url': 'https://example.org/shop'}]
    kept, _n, dropped = searx.process(rows, 'image', 15, cfg['blocklist'], [], set(), limits={'min_short': 400, 'video_hosts': hosts})
    assert [c['title'] for c in kept] == ['A shop'] and dropped == {'video_thumbnail': 2}, (kept, dropped)
    kept, _n, dropped = searx.process(rows, 'image', 15, cfg['blocklist'], [], set(), limits={'min_short': 400, 'video_hosts': []})
    assert len(kept) == 3 and not dropped, 'an empty list switches it off'
    kept, _n, dropped = searx.process([{'engine': 'youtube', 'title': 'Shop tour', 'url': 'https://www.youtube.com/watch?v=AAAAAAAAAAA'}],
                                      'video', 15, cfg['blocklist'], [], set(), allowed_hosts=cfg['video']['allowed_hosts'],
                                      limits={'video_hosts': hosts})
    assert len(kept) == 1 and not dropped, 'the video lane is not touched'
    # of a Google Images answer they are left out before `keep` is counted
    answer = [{'engine': serpapi.ENGINE_IMAGES, 'engines': [serpapi.ENGINE_IMAGES], 'title': r['title'], 'url': r['url'],
               'img_src': r['img_src'], 'thumbnail_src': None, 'resolution': '1600 x 1200', 'content': ''} for r in rows]
    asked = serpapi._round
    serpapi._round = lambda queries, cfg, left, kind, info, owed=(): ([('hi-fi shop 1980', answer)], dict(info, used=True))
    try:
        found, info = serpapi.images(['hi-fi shop 1980'], cfg, lambda: 60, 400)
    finally:
        serpapi._round = asked
    assert info['left_out'] == {'video_thumbnail': 2} and [r['title'] for r in found[0][1]] == ['A shop'], (info, found)


def test_plan_listing():
    close_active()
    plan = {'beats': [{'units': [{'intent': {'must_avoid': ['gavel']}, 'shots': [
        dict(SHOT, shot_id='p_std'), dict(SHOT, shot_id='p_hero', tier='hero'), dict(SHOT, shot_id='p_done')]}]}]}
    pf = TMP / 'plan.json'
    pf.write_text(json.dumps(plan), encoding='utf-8')
    cli('shot.py', 'begin', '--plan', pf, '--shot-id', 'p_done')
    cli('shot.py', 'finish', '--force')
    rc, j = cli('shot.py', 'plan', '--plan', pf)
    assert rc == 0 and j['total'] == 3 and j['done'] == 1 and j['next'] == 'p_hero', j
    rc, j = cli('shot.py', 'begin', '--plan', pf, '--shot-id', 'p_hero')
    assert rc == 0 and j['brief']['unit_must_avoid'] == ['gavel'] and j['clock']['limit_s'] == 720, j
    assert j['shot_no'] == 2, 'a shot opened by its id still knows its number in the plan'
    cli('shot.py', 'finish', '--force')
    # a shot is also named by its number: the shots of a plan count from 1 in the order of the file
    rc, j = cli('shot.py', 'plan', '--plan', pf, '--all')
    assert {r['shot_id']: r['no'] for r in j['shots']} == {'p_std': 1, 'p_hero': 2, 'p_done': 3}, j
    rc, j = cli('shot.py', 'begin', '--plan', pf, '--shot-no', 1)
    assert rc == 0 and j['shot_id'] == 'p_std' and j['shot_no'] == 1 and j['brief']['unit_must_avoid'] == ['gavel'], j
    rc, j = cli('shot.py', 'finish', '--force')
    assert j['answer'] == {'shot_no': 1, 'shot_id': 'p_std', 'found': False, 'status': 'not_found', 'wanted': 1, 'count': 0,
                           'complete': False, 'stopped_by': 'incomplete', 'reason': 'incomplete', 'media': []}, j
    assert j['answer']['reason'] == j['result']['reason']
    assert cli('shot.py', 'finish', '--shot-id', 'p_std')[1]['answer'] == j['answer'], 'a finished shot answers the same again'
    rc, j = cli('shot.py', 'begin', '--plan', pf, '--shot-no', 3)       # finished before
    assert rc == 0 and j['cached'] is True and j['shot_id'] == 'p_done' and j['answer']['shot_no'] == 3, j
    assert j['answer']['found'] is False and j['answer']['status'] == 'not_found'
    rc, j = cli('shot.py', 'begin', '--plan', pf, '--shot-no', 4)
    assert rc == 1 and j['error'] == 'shot_not_in_plan' and j['shots_in_plan'] == 3 and '1 to 3' in j['hint'], j
    assert cli('shot.py', 'begin', '--plan', pf, '--shot-no', 0)[1]['error'] == 'shot_not_in_plan'
    assert cli('shot.py', 'begin', '--plan', pf)[1]['error'] == 'shot_not_in_plan', 'a plan alone names no shot'


def test_plan_that_holds_another_shot_under_an_id():
    """A plan that is written anew can hold another shot under an id of the plan before it (a real plan kept 133 of
    201 ids, each with another subject). What was found for the earlier shot is not this shot's answer: begin keeps
    it aside (<state>/shots_earlier/<id>@<time>) and starts the shot anew, plan counts the shot as not done, and the
    shots of the new plan are not kept off what the earlier plan chose. A shot of which only fields changed that do
    not say what is searched stays finished."""
    from smflib import shotstate as SS
    close_active()
    pic = dict(SHOT, allowed_sources=['archive_scan', 'commons'])
    kept = {'kept': list(SS.ASK_KEYS)}

    # ---- what counts as another shot
    assert SS.changed(dict(kept, shot=pic), dict(pic, narration='Other words.', dur=9, tier='hero', _audit_sig='x',
                                                 soft_prefs=['warm light'], takeaway='t')) == []
    assert SS.changed(dict(kept, shot=pic), dict(pic, shot_idea='  Slow drift  past a lamp-lit stereo stack. ', must_show=[],
                                                 allowed_sources=['commons', 'archive_scan'], doc_query=None)) == [], \
        'runs of blanks, the order of the sources and empty fields do not make another shot'
    other = dict(pic, subject=dict(pic['subject'], entity='Shortwave receiver on a workbench'),
                 search_hints=['shortwave receiver workbench 1960s'])
    assert SS.changed(dict(kept, shot=pic), other) == ['subject', 'search_hints']
    assert SS.changed(dict(kept, shot=pic), dict(pic, allowed_sources=['archive_scan'])) == ['allowed_sources']
    two = {'axis': 'x', 'items': [{'label': 'L', 'subject': 'radio dial', 'search_hints': ['radio dial close-up']},
                                  {'label': 'R', 'subject': 'shellac record', 'search_hints': ['shellac record label']}]}
    side = dict(pic, compare=two)
    assert SS.changed(dict(kept, shot=side), dict(pic, compare=dict(two, axis='y', rows=[], same_framing=True))) == []
    assert SS.changed(dict(kept, shot=side), dict(pic, compare={'items': two['items'][:1] + [{'subject': 'wax cylinder'}]})) \
        == ['compare']
    # a state of a version that did not keep `compare` says nothing about it; a later one without the mark does
    assert SS.changed({'shot': pic}, side) == [] and SS.changed({'shot': side}, pic) == ['compare']
    assert SS.changed({'shot': pic}, other) == ['subject', 'search_hints'], 'an old state is compared by what it always kept'
    # a shot that was only what a request said of it (no plan) is not compared
    assert SS.changed({'shot': {'shot_id': 'x', 'shot_idea': 'a line'}, 'kept': []}, other) == []
    # nor is such a state of the version before, which did not mark it; a request's shot that came from a plan is
    assert SS.changed({'shot': {'shot_id': 'x', 'shot_idea': 'a line'}, 'given': {'bar': None}}, other) == []
    assert SS.changed({'shot': pic, 'given': {'bar': None}}, other) == ['subject', 'search_hints']

    # ---- the plan before: a and b ended with a picture, c found nothing, d is still open
    a, b, c, d, e = 'chg_a', 'chg_b', 'chg_c', 'chg_d', 'chg_e'

    def plan_file(name, *shots):
        f = TMP / f'{name}.json'
        f.write_text(json.dumps({'beats': [{'units': [{'shots': list(shots)}]}]}), encoding='utf-8')
        return f

    def picture(sid, n):
        f = TMP / f'chg_{n}.bin'
        f.write_bytes(bytes([n]) * (5000 + n))
        st = state_of(sid)
        st['cands'] = {'i01': {'cand_id': 'i01', 'lane': 'image', 'state': 'ready', 'file': str(f), 'title': f'picture {n}',
                               'engine': 'flickr', 'url': f'https://example.org/chg{n}', 'key': f'img:{n:016x}', 'dhash': n,
                               'verdict': {'accepted': True, 'score': .9, 'usable_as': 'representative'}}}
        put_state(sid, st)

    def aside(sid):
        return sorted(x.name for x in (C.state_dir() / 'shots_earlier').glob(f'{sid}@*'))

    before = plan_file('chg_plan1', *[dict(pic, shot_id=i) for i in (a, b, c, d)])
    for n, sid in enumerate((a, b), 1):
        assert cli('shot.py', 'begin', '--plan', before, '--shot-id', sid)[0] == 0
        picture(sid, n)
        assert cli('shot.py', 'finish')[1]['result']['status'] == 'image'
    assert cli('shot.py', 'begin', '--plan', before, '--shot-id', c)[0] == 0
    assert cli('shot.py', 'finish', '--force')[1]['result']['status'] == 'not_found'
    assert cli('shot.py', 'begin', '--plan', before, '--shot-id', d)[0] == 0
    assert (C.out_dir() / a / 'image.bin').exists() and state_of(a)['kept'] == list(SS.ASK_KEYS)
    assert cli('shot.py', 'plan', '--plan', before)[1]['done'] == 3 and not (C.state_dir() / 'shots_earlier').exists()

    # ---- the plan after it: the same ids. a has another subject, b only other words and another length, c another
    # hard constraint, d another idea; e is new
    b_now = dict(pic, shot_id=b, narration='The same deck, said in other words.', dur=7.0, target_s=7.0, tier='hero')
    after = plan_file('chg_plan2', dict(other, shot_id=a), b_now,
                      dict(pic, shot_id=c, hard_constraints=['Tube-era equipment only']),
                      dict(pic, shot_id=d, shot_idea='A hand turns the tuning knob.'), dict(pic, shot_id=e))
    rc, j = cli('shot.py', 'plan', '--plan', after, '--all')
    rows = {r['shot_id']: r for r in j['shots']}
    assert rc == 0 and (j['total'], j['done'], j['todo'], j['changed']) == (5, 1, 4, 3) and 'not their answer' in j['note'], j
    assert rows[a]['state'] == 'pending' and rows[a]['changed'] is True and rows[a]['result'] is None, rows[a]
    assert rows[d]['state'] == 'pending' and rows[d]['changed'] is True, 'the open shot of the plan before is not this shot'
    assert rows[b]['state'] == 'done' and rows[b]['result'] == 'image' and 'changed' not in rows[b], rows[b]
    assert rows[e]['state'] == 'pending' and 'changed' not in rows[e]
    # the same shot in other words keeps its result
    rc, j = cli('shot.py', 'begin', '--plan', after, '--shot-id', b)
    assert rc == 0 and j['cached'] is True and j['answer']['found'] is True and 'shot_changed' not in j, j
    # another shot is being worked on: nothing is moved
    rc, j = cli('shot.py', 'begin', '--plan', after, '--shot-id', a)
    assert rc == SS.EXIT_BUSY and j['error'] == 'busy' and j['active_shot'] == d, j
    assert state_of(a)['status'] == 'done' and (C.out_dir() / a / 'image.bin').exists() and not aside(a)

    # the open shot: what was read for the earlier one is of no use to this one
    rc, j = cli('shot.py', 'begin', '--plan', after, '--shot-id', d)
    ch = j.get('shot_changed') or {}
    assert rc == 0 and j['resumed'] is False and ch['fields'] == ['shot_idea'] and ch['earlier'] == 'open', j
    assert j['brief']['shot_idea'] == 'A hand turns the tuning knob.' and j['next'] == 'search.py --lane image', j
    # the media of the plan's other shots: b's picture, not the one a had for another subject
    assert j['media_of_other_shots'] == 1 and state_of(d)['used_elsewhere'][0]['shot_id'] == b, j
    folder = pathlib.Path(ch['kept_in'])
    assert folder.parent == C.state_dir() / 'shots_earlier' and folder.name in aside(d), ch
    assert sorted(x.name for x in folder.iterdir()) == ['state.json'], 'an open shot had no result and no out folder'
    assert C.read_json(folder / 'state.json')['shot']['shot_idea'] == pic['shot_idea']
    assert cli('shot.py', 'finish', '--force')[0] == 0

    # the finished shot: its result and its media are kept aside, and the shot is searched anew
    rc, j = cli('shot.py', 'begin', '--plan', after, '--shot-id', a)
    ch = j.get('shot_changed') or {}
    assert rc == 0 and j['resumed'] is False and 'cached' not in j, j
    assert ch['fields'] == ['subject', 'search_hints'] and ch['earlier'] == 'image' and 'not_moved' not in ch, ch
    assert "not this shot's answer" in ch['note'] and j['brief']['subject'] == 'Shortwave receiver on a workbench', j
    folder = pathlib.Path(ch['kept_in'])
    assert sorted(x.name for x in folder.iterdir()) == ['out', 'result.json', 'state.json'], list(folder.iterdir())
    assert sorted(x.name for x in (folder / 'out').iterdir()) == ['image.bin', 'result.json']
    assert C.read_json(folder / 'result.json')['media']['title'] == 'picture 1'
    assert not (C.out_dir() / a).exists(), 'the out folder of the earlier shot is no longer under the id'
    st = state_of(a)
    assert st['status'] == 'running' and st['cands'] == {} and st['shot']['subject']['entity'].startswith('Shortwave'), st
    assert cli('shot.py', 'finish', '--force')[1]['result']['status'] == 'not_found'
    rc, j = cli('shot.py', 'begin', '--plan', after, '--shot-id', a)
    assert rc == 0 and j['cached'] is True and 'shot_changed' not in j and len(aside(a)) == 1, 'now it is this shot'
    rc, j = cli('shot.py', 'plan', '--plan', after)
    assert (j['done'], j['todo'], j['changed']) == (3, 2, 1) and [r['shot_id'] for r in j['shots']] == [c, e], j

    # --force on a shot that changed keeps the earlier result too (--force on the same shot deletes it, as before)
    rc, j = cli('shot.py', 'begin', '--plan', after, '--shot-id', c, '--force')
    ch = j.get('shot_changed') or {}
    assert rc == 0 and ch['fields'] == ['hard_constraints'] and ch['earlier'] == 'not_found', j
    assert sorted(x.name for x in pathlib.Path(ch['kept_in']).iterdir()) == ['out', 'result.json', 'state.json']
    assert cli('shot.py', 'finish', '--force')[0] == 0
    rc, j = cli('shot.py', 'begin', '--plan', after, '--shot-id', c, '--force')
    assert rc == 0 and 'shot_changed' not in j and len(aside(c)) == 1, j
    assert cli('shot.py', 'finish', '--force')[0] == 0

    # the id changes hands a second time: another folder, the first one stays
    third = plan_file('chg_plan3', dict(pic, shot_id=a))
    rc, j = cli('shot.py', 'begin', '--plan', third, '--shot-id', a)
    assert rc == 0 and j['shot_changed']['earlier'] == 'not_found' and len(aside(a)) == 2, (j, aside(a))
    assert cli('shot.py', 'finish', '--force')[0] == 0

    # a single shot file is compared the same way
    assert cli('shot.py', 'begin', '--shot', shot_file(dict(pic, shot_id='chg_f')))[0] == 0
    assert cli('shot.py', 'finish', '--force')[0] == 0
    rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(other, shot_id='chg_f')))
    assert rc == 0 and j['shot_changed']['fields'] == ['subject', 'search_hints'] and j['resumed'] is False, j
    assert cli('shot.py', 'finish', '--force')[0] == 0


def test_several_media_per_shot():
    """A shot can be asked for several media (shot.py begin --min-media N; 1 by default). It stops as soon as that
    many are ready, videos and pictures counted together; else it runs to its limit and returns what it has."""
    from smflib import shotstate as SS
    close_active()
    pic_shot = dict(SHOT, allowed_sources=['archive_scan'])

    def begin(sid, *args, shot=None, wrap=None):
        body = dict(shot or pic_shot, shot_id=sid)
        return cli('shot.py', 'begin', '--shot', shot_file(dict(wrap, shot=body) if wrap else body, name=sid), *args)

    def ready(n, score, lane='image'):
        f = TMP / f'several_{lane}_{n}.bin'
        f.write_bytes(bytes([n]) * (4000 + n))
        cid = f"{lane[0]}0{n}"
        c = {'cand_id': cid, 'lane': lane, 'state': 'ready', 'file': str(f), 'title': f'{lane} {n}', 'engine': 'flickr',
             'url': f'https://example.org/{cid}', 'verdict': {'accepted': True, 'score': score, 'usable_as': 'representative'}}
        c.update({'key': f'img:m{n}', 'dhash': n} if lane == 'image' else {'key': f'yt:AAAAAAAAAA{n}'})
        if lane == 'video':
            c['verdict'].update(in_s=10.0, out_s=16.0)
        return cid, c

    def put(sid, cands, **lane):
        st = state_of(sid)
        st['cands'] = dict(cands)
        for name, values in lane.items():
            st['lanes'][name].update(values)
        put_state(sid, st)
        return st

    def out_files(sid):
        return sorted(f.name for f in (C.out_dir() / sid).iterdir() if f.name != 'result.json')

    # a machine with no setting of its own: three media, and the time of three
    import yaml
    shipped = yaml.safe_load((ROOT / 'config' / 'thresholds.yml').read_text(encoding='utf-8'))
    assert shipped['result'] == {'min_media': 3, 'max_media': 6} and shipped['time']['extra_per_media'] == 0.5
    plain = TMP / 'state_default'
    plain.mkdir()
    (plain / 'config.local.yml').write_text('searxng:\n  url: "http://127.0.0.1:9"\n', encoding='utf-8')
    env = dict(os.environ, SMF_STATE=str(plain), SMF_OUT=str(TMP / 'out_default'))
    rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(pic_shot, shot_id='t012_default')), env=env)
    assert rc == 0 and j['media_wanted'] == 3 and j['clock']['limit_s'] == 360, j
    rc, j = cli('shot.py', 'finish', '--force', env=env)
    assert rc == 0 and j['answer']['wanted'] == 3 and j['answer']['found'] is False, j
    rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(pic_shot, shot_id='t012_one')), '--min-media', 1, env=env)
    assert rc == 0 and j['media_wanted'] == 1 and j['clock']['limit_s'] == 180, 'one media can still be asked for'
    cli('shot.py', 'finish', '--force', env=env)

    # the time grows with the number: half the limit for every media beyond the first; a given limit stays as given
    rc, j = begin('t012_time')
    assert rc == 0 and j['media_wanted'] == 1 and j['clock']['limit_s'] == 180, j
    cli('shot.py', 'finish', '--force')
    rc, j = begin('t012_time3', '--min-media', 3)
    assert rc == 0 and j['media_wanted'] == 3 and j['clock']['limit_s'] == 360, j
    cli('shot.py', 'finish', '--force')
    rc, j = begin('t012_both', '--min-media', 3, shot=SHOT)
    assert rc == 0 and j['clock']['limit_s'] == 960 and 590 < j['clock']['video_remaining_s'] <= 600, \
        f"both lanes: 480 s becomes 960 s and the video lane's 300 s becomes 600 s: {j['clock']}"
    cli('shot.py', 'finish', '--force')
    rc, j = begin('t012_given', '--min-media', 3, '--time-limit', 200)
    assert rc == 0 and j['media_wanted'] == 3 and j['clock']['limit_s'] == 200, j
    cli('shot.py', 'finish', '--force')
    rc, j = begin('t012_cap', '--min-media', 99)
    assert rc == 0 and j['media_wanted'] == 6, 'result.max_media caps the number'
    cli('shot.py', 'finish', '--force')
    rc, j = begin('t012_wrap', wrap={'min_media': 2})
    assert rc == 0 and j['media_wanted'] == 2 and j['clock']['limit_s'] == 270, 'an input file can say how many it wants'
    cli('shot.py', 'finish', '--force')

    # two of three are ready, a search round and time are left: the shot is not closed on a bare finish
    sid = 't012_short'
    begin(sid, '--min-media', 3)
    put(sid, [ready(1, .9), ready(2, .7)], image={'started': True, 'rounds_done': 1, 'rounds_total': 3})
    sh = SS.load(sid, tick=False)
    assert sh.want() == 3 and sh.read_max() == C.config()['video']['deep_read_max'] + 4
    assert sh.progress() == {'media_ready': 2, 'media_wanted': 3, 'stop_lane': False}
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and j['error'] == 'work_left' and (j['media_ready'], j['media_wanted']) == (2, 3), j
    assert 'Only 2 of 3 media are ready' in j['hint'] and 'image search round 2 of 3' in j['todo'][0], j
    rc, j = cli('shot.py', 'finish', '--force')
    r, a = j['result'], j['answer']
    assert rc == 0 and r['status'] == 'image' and (r['wanted'], r['count'], r['stopped_by']) == (3, 2, 'incomplete'), r
    assert a['found'] is True and a['complete'] is False and a['count'] == 2 and a['stopped_by'] == 'incomplete'
    assert [m['cand_id'] for m in a['media']] == ['i01', 'i02'] and 'reason' not in a
    assert out_files(sid) == ['image.bin', 'image_2.bin'], out_files(sid)
    assert pathlib.Path(a['media'][1]['file']).read_bytes() == bytes([2]) * 4002, 'every chosen media has its file in the out folder'

    # a third one arrives through the judge: the shot can stop
    sid = 't012_judge'
    begin(sid, '--min-media', 3)
    third = dict(ready(3, 0)[1], state='full', verdict=None, width=1600, height=1200, eff_short=1200)
    put(sid, [ready(1, .9), ready(2, .7), ('i03', third)], image={'started': True, 'rounds_done': 1, 'rounds_total': 3})
    rc, j = cli('shot.py', 'judge', '--cand', 'i03', '--stage', 'full', '--nf', .9, '--fi', .9, '--eq', .8, '--tf', .9,
                '--usable-as', 'representative', '--crop169', 'yes', '--ai-imagery', 'no', '--obs', 'a den with a hi-fi rack')
    assert rc == 0 and j['verdict']['accepted'] and (j['media_ready'], j['media_wanted'], j['stop_lane']) == (3, 3, True), j
    assert j['next'] == 'shot.py finish'
    rc, j = cli('shot.py', 'finish')
    r, a = j['result'], j['answer']
    assert rc == 0 and (r['wanted'], r['count'], r['stopped_by']) == (3, 3, 'enough') and a['complete'] is True, r
    assert [m['cand_id'] for m in a['media']] == ['i01', 'i03', 'i02'], 'best first'
    assert r['media']['cand_id'] == 'i01' and [m['cand_id'] for m in r['alternates']] == ['i03', 'i02']
    assert out_files(sid) == ['image.bin', 'image_2.bin', 'image_3.bin']

    # more passed than were wanted: the answer holds the wanted number, the rest stays in `alternates` without a copy
    sid = 't012_more'
    begin(sid, '--min-media', 2)
    put(sid, [ready(1, .9), ready(2, .7), ready(3, .85)], image={'started': True, 'rounds_done': 3, 'rounds_total': 3})
    rc, j = cli('shot.py', 'finish')
    r, a = j['result'], j['answer']
    assert rc == 0 and [m['cand_id'] for m in a['media']] == ['i01', 'i03'] and a['count'] == 2 and a['complete'], a
    assert [m['cand_id'] for m in r['alternates']] == ['i03', 'i02'] and out_files(sid) == ['image.bin', 'image_2.bin']
    assert r['alternates'][1]['file'].endswith('several_image_2.bin'), 'the one beyond the wanted number is not copied'

    # three passed but none is good: the shot goes on while it can
    sid = 't012_weak'
    begin(sid, '--min-media', 3)
    put(sid, [ready(1, .78), ready(2, .7), ready(3, .75)], image={'started': True, 'rounds_done': 1, 'rounds_total': 3})
    assert SS.load(sid, tick=False).progress() == {'media_ready': 3, 'media_wanted': 3, 'stop_lane': False}
    rc, j = cli('shot.py', 'finish')                     # the wanted number is there: finish is the judge's call
    assert rc == 0 and j['answer']['complete'] is True and j['result']['stopped_by'] == 'enough', j

    # out of time with two of three: what is there is returned, and it says so
    sid = 't012_late'
    begin(sid, '--min-media', 3)
    st = put(sid, [ready(1, .9), ready(2, .7)], image={'started': True, 'rounds_done': 1, 'rounds_total': 3})
    st['used_s'] = st['limit_s']
    put_state(sid, st)
    rc, j = cli('shot.py', 'finish')
    a = j['answer']
    assert rc == 0 and a['found'] and (a['wanted'], a['count'], a['complete'], a['stopped_by']) == (3, 2, False, 'time_limit'), a

    # every round searched, nothing pending: exhausted
    sid = 't012_dry'
    begin(sid, '--min-media', 3)
    put(sid, [ready(1, .9)], image={'started': True, 'rounds_done': 3, 'rounds_total': 3})
    rc, j = cli('shot.py', 'finish')
    assert rc == 0 and (j['answer']['count'], j['answer']['stopped_by']) == (1, 'exhausted'), j['answer']
    rc, j = begin('t012_dry', '--min-media', 3)          # asked again for the same number: its answer, no new search
    assert rc == 0 and j['cached'] is True and j['answer']['count'] == 1, j

    # a video and a picture count together; the video stands first; with one clip the picture lane must fill up
    sid = 't012_mixed'
    begin(sid, '--min-media', 2, shot=SHOT)
    put(sid, [ready(1, .7, 'video')], video={'started': True, 'rounds_done': 2, 'rounds_total': 2})
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and j['error'] == 'work_left' and j['todo'] == ['the image lane was not started: search.py --lane image'], j
    put(sid, [ready(1, .7, 'video'), ready(2, .95)], video={'started': True, 'rounds_done': 2, 'rounds_total': 2},
        image={'started': True, 'rounds_done': 1, 'rounds_total': 3})
    assert SS.load(sid, tick=False).enough() is True
    rc, j = cli('shot.py', 'finish')
    r, a = j['result'], j['answer']
    assert rc == 0 and r['status'] == 'video' and [(m['kind'], m['cand_id']) for m in a['media']] == [('video', 'v01'), ('image', 'i02')], a
    assert a['stopped_by'] == 'enough' and out_files(sid) == ['clip.bin', 'image_2.bin'], out_files(sid)

    # a shot finished for one media and asked again for three is opened again where it stopped: what it found stays
    sid = 't012_again'
    begin(sid)
    put(sid, [ready(1, .9)], image={'started': True, 'rounds_done': 1, 'rounds_total': 3})
    rc, j = cli('shot.py', 'finish')
    assert rc == 0 and j['answer']['wanted'] == 1 and j['answer']['complete'] is True and out_files(sid) == ['image.bin']
    rc, j = begin(sid)
    assert rc == 0 and j['cached'] is True and j['answer']['count'] == 1
    rc, j = begin(sid, '--min-media', 1)
    assert rc == 0 and j['cached'] is True, 'asked for no more than it has: the same answer'
    used = state_of(sid)['used_s']
    rc, j = begin(sid, '--min-media', 3)
    assert rc == 0 and j.get('cached') is None and j['resumed'] is True and (j['media_ready'], j['media_wanted']) == (1, 3), j
    assert j['reopened'] == 'finished before for 1 media with 1 found; it now looks for 3', j
    assert j['clock']['limit_s'] == 360 and j['clock']['used_s'] < used + 5, f"the time of three media, no pause charged: {j['clock']}"
    assert [(c['id'], c['state'], c['score']) for c in j['candidates']] == [('i01', 'ready', 0.9)], 'what it found is still there'
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and j['error'] == 'work_left' and (j['media_ready'], j['media_wanted']) == (1, 3), j
    rc, j = cli('shot.py', 'finish', '--force')
    a = j['answer']
    assert rc == 0 and a['found'] and (a['wanted'], a['count'], a['complete']) == (3, 1, False), a
    assert [m['cand_id'] for m in a['media']] == ['i01'] and out_files(sid) == ['image.bin'], 'the picture found before is kept'
    rc, j = begin(sid, '--min-media', 3)
    assert rc == 0 and j['cached'] is True, 'finished for three already: not opened a second time'
    rc, j = begin(sid, '--force')                        # --force starts from nothing; old files do not stay behind
    assert rc == 0 and j['resumed'] is False and j['media_wanted'] == 1
    rc, j = cli('shot.py', 'finish', '--force')
    assert rc == 0 and j['answer']['found'] is False and out_files(sid) == [], 'the picture of the earlier run is gone'
    # a shot that searched everything and found nothing is not opened again for a larger number
    rc, j = begin('t012_none')
    put('t012_none', [], image={'started': True, 'rounds_done': 3, 'rounds_total': 3})
    rc, j = cli('shot.py', 'finish')
    assert rc == 0 and j['result']['reason'] == 'exhausted', j
    rc, j = begin('t012_none', '--min-media', 3)
    assert rc == 0 and j['cached'] is True and j['answer']['found'] is False, j

    # an answer written before this version had no `wanted`: it reads as one media wanted
    import shot as SH
    old = {'shot_id': 'x', 'status': 'video', 'media': {'cand_id': 'v01'}, 'alternates': [{'cand_id': 'v02'}]}
    assert SH.answer(7, old) == {'shot_no': 7, 'shot_id': 'x', 'found': True, 'status': 'video', 'wanted': 1, 'count': 1,
                                 'complete': True, 'stopped_by': 'enough', 'media': [{'cand_id': 'v01'}]}
    assert SH.answer(None, None) == {'found': False, 'wanted': 1, 'count': 0, 'complete': False, 'media': []}


def test_finish_asks_for_unfinished_work():
    """A shot with nothing found, work left and time left is not closed on a bare `finish`: it names what to do.
    Candidates can be dismissed by their titles; then the shot is exhausted, not incomplete."""
    from smflib import shotstate as SS
    close_active()
    sid = 't009_s01'
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid)))
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and j['error'] == 'work_left' and j['time_left_s'] > 400, j
    assert any('video lane was not started' in t for t in j['todo']) and any('image lane was not started' in t for t in j['todo']), j['todo']

    st = state_of(sid)
    st['lanes_allowed'] = ['video']
    st['lanes']['video'].update(started=True, rounds_done=2, rounds_total=2)
    st['cands'] = {f'v0{n}': {'cand_id': f'v0{n}', 'lane': 'video', 'state': 'new', 'key': f'yt:AAAAAAAAAA{n}', 'round': 1,
                              'engine': 'bing videos', 'title': f'modern explainer {n}',
                              'url': f'https://www.youtube.com/watch?v=AAAAAAAAAA{n}'} for n in (1, 2, 3)}
    st['cands']['v01']['state'] = 'meta'
    put_state(sid, st)
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and len(j['todo']) == 1 and 'v01' in j['todo'][0] and '--reject' in j['todo'][0], j['todo']
    rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--stage', 'coarse', '--reject', 'OFF_INTENT')
    assert rc == 0, j
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and '2 video candidates were never read' in j['todo'][0] and '--reject-rest' in j['todo'][0], j['todo']
    rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--reject-rest', 'OFF_INTENT')
    assert rc == 0 and j['rejected_by_title'] == 2, j
    rc, j = cli('shot.py', 'finish')
    r = j['result']
    assert rc == 0 and r['status'] == 'not_found' and r['reason'] == 'exhausted' and r['lanes']['video'] == 'none', r
    assert [x['reason'] for x in r['rejected']] == ['judge:OFF_INTENT (by metadata)', 'judge:OFF_INTENT (by title)',
                                                    'judge:OFF_INTENT (by title)'], r['rejected']
    assert (r['rejected_total'], r['rejected_by_metadata'], r['rejected_by_title']) == (3, 1, 2), r
    assert all(x['engine'] == 'bing videos' for x in r['rejected']) and r['unread_total'] == 0, r['rejected']

    # The number of videos read does not close the lane. Eight read, four unread and time left: finish asks for them.
    # (Six read used to end the shot as `exhausted`; a real shot stopped that way with 49 unread and 164 s left.)
    sid = 't009_s03'
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid)))
    st = state_of(sid)
    st['lanes_allowed'] = ['video']
    st['lanes']['video'].update(started=True, rounds_done=2, rounds_total=2)
    st['cands'] = {}
    for n in range(1, 13):
        c = {'cand_id': f'v{n:02d}', 'lane': 'video', 'key': f'yt:BBBBBBBBB{n:02d}', 'round': 2, 'engine': 'youtube',
             'title': f'deck demo {n}', 'url': f'https://www.youtube.com/watch?v=BBBBBBBBB{n:02d}'}
        if n in (2, 10, 11, 12):
            c['state'] = 'new'
        elif n == 8:                                     # fine frames were made, without a coarse pass: frames were seen
            c.update(state='fine', fine=[{'t0': 90.0, 't1': 110.0, 'cuts': [], 'takes': [[90, 110, 20]]}])
        elif n == 9:                                     # its metadata was read, no sheet was made
            c['state'] = 'meta'
        else:
            c.update(state='rejected', reject_reason='judge:OFF_INTENT', coarse={'mode': 'storyboard'})
        st['cands'][c['cand_id']] = c
    put_state(sid, st)
    assert SS.load(sid, tick=False).read_max() == 6
    rc, j = cli('shot.py', 'finish')                     # the two half-read ones come first
    assert rc == 1 and 'v08, v09' in j['todo'][0] and 'look at their frames' in j['todo'][0], j['todo']
    # A rejection says whether frames were looked at. (A real shot rejected five of the six videos it had read
    # straight after their metadata, and its result could not tell them from the one that was looked at.)
    rc, j = cli('shot.py', 'judge', '--cand', 'v08', '--stage', 'coarse', '--reject', 'OFF_INTENT')
    assert rc == 1 and j['error'] == 'obs_needed', 'a video that was looked at is rejected with a word on what was seen'
    said = ('a single-well deck on a bench; no second door anywhere. The camera stays wide on the whole rack for the '
            'length of the video, and the only hand that enters the frame presses the power key of the amplifier above '
            'the deck, never a key of the deck itself, so nothing here shows a cassette door at all')
    assert len(said) > 250
    rc, j = cli('shot.py', 'judge', '--cand', 'v08', '--stage', 'coarse', '--reject', 'OFF_INTENT', '--obs', said)
    assert rc == 0 and j['frames_seen'] is True and j['note'] is None, j
    rc, j = cli('shot.py', 'judge', '--cand', 'v09', '--stage', 'coarse', '--reject', 'OFF_INTENT')
    assert rc == 0 and j['frames_seen'] is False and 'by metadata' in j['note'], j
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and j['error'] == 'work_left' and '4 video candidates were never read' in j['todo'][0], j
    assert 'video_meta.py --cand v02' in j['todo'][0] and '--keep' in j['todo'][0], j['todo']
    rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--keep', 'v11', '--reject-rest', 'OFF_INTENT')
    assert rc == 0 and j['order'] == ['v11'] and j['rejected_by_title'] == 3, j
    rc, j = cli('shot.py', 'finish')                     # the one that was kept is still to be read
    assert rc == 1 and '1 video candidates were never read' in j['todo'][0] and '--cand v11' in j['todo'][0], j['todo']
    rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--reject', 'v11:WRONG_SUBJECT')
    assert rc == 0, j
    rc, j = cli('shot.py', 'finish')
    r = j['result']
    assert rc == 0 and r['reason'] == 'exhausted' and r['unread_total'] == 0, r
    # the result lists the videos that were looked at first, and counts the ones that were not
    assert [x['cand_id'] for x in r['rejected']] == ['v01', 'v03', 'v04', 'v05', 'v06', 'v07', 'v08', 'v09', 'v02', 'v10',
                                                     'v11', 'v12'], [x['cand_id'] for x in r['rejected']]
    assert [x['reason'] for x in r['rejected']][6:] == [
        'judge:OFF_INTENT', 'judge:OFF_INTENT (by metadata)', 'judge:OFF_INTENT (by title)', 'judge:OFF_INTENT (by title)',
        'judge:WRONG_SUBJECT (by title)', 'judge:OFF_INTENT (by title)'], r['rejected'][6:]
    assert (r['rejected_total'], r['rejected_by_metadata'], r['rejected_by_title']) == (12, 1, 4), r
    seen = {x['cand_id']: x.get('observation') for x in r['rejected']}       # what the judge said it saw travels along
    assert seen['v08'] == said and seen['v09'] is None, 'the whole sentence, not its first 200 characters'

    # Unread candidates whose titles name the shot's subject are not dismissed wholesale while there is time to look
    # at them. (Real shots closed with 91 and 150 s left after dismissing demos of the very machine they wanted.)
    from smflib import searx
    deck = {'subject': {'entity': 'Analog dual-cassette dubbing deck'}, 'shot_idea': 'the second well, the door swings shut'}
    assert searx.names_subject('Pioneer Stereo Double Cassette Deck Player Product Demo CT-W502R', deck) == 2
    assert searx.names_subject('Cassette Play Sound Effect', deck) == 0, 'one shared word names nothing'
    assert searx.names_subject('The door swings shut on the well', deck) == 0, 'none of them is a word of the subject'
    sid = 't009_s04'
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid)))
    st = state_of(sid)
    st['lanes_allowed'] = ['video']
    st['lanes']['video'].update(started=True, rounds_done=2, rounds_total=2)
    titles = {'v01': 'cat on a sofa', 'v02': 'Marantz cassette deck demo', 'v03': 'Akai cassette deck test',
              'v04': 'component stereo cassette deck review', 'v05': 'cassette sound effect'}
    st['cands'] = {cid: {'cand_id': cid, 'lane': 'video', 'state': 'new', 'key': f'yt:CCCCCCCCC{cid[1:]}', 'round': 2,
                         'engine': 'youtube', 'title': t, 'url': f'https://www.youtube.com/watch?v=CCCCCCCCC{cid[1:]}'}
                   for cid, t in titles.items()}
    put_state(sid, st)
    rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--reject-rest', 'OFF_INTENT')
    assert rc == 0 and j['held_for_reading'] == ['v04', 'v02', 'v03'] and j['rejected_by_title'] == 2, j   # best match first
    assert 'not dismissed' in j['note'] and j['next'] == 'video_meta.py --cand v04 v02', j
    assert state_of(sid)['lanes']['video']['order'] == ['v04', 'v02', 'v03']
    rc, j = cli('shot.py', 'finish')
    assert rc == 1 and '3 video candidates were never read' in j['todo'][0], j['todo']
    rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--reject', 'v02:OFF_INTENT')     # by name, with its reason
    assert rc == 0 and state_of(sid)['cands']['v02']['reject_reason'] == 'judge:OFF_INTENT (by title)', j
    rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--keep', 'v03', '--reject-rest', 'OFF_INTENT')
    assert rc == 0 and j['order'] == ['v03'] and j['held_for_reading'] == ['v04'], 'the one kept by name, then the held one'
    st = state_of(sid)                                   # the clock is nearly out: nothing is held back any more
    st['used_s'] = 425.0
    put_state(sid, st)
    rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--reject-rest', 'OFF_INTENT')
    assert rc == 0 and j['held_for_reading'] is None and j['rejected_by_title'] == 2, j
    rc, j = cli('shot.py', 'finish')
    assert rc == 0 and j['result']['reason'] == 'exhausted' and j['result']['rejected_by_title'] == 5, j['result']

    sid = 't009_s02'                                     # --force closes it as it is
    cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid)))
    rc, j = cli('shot.py', 'finish', '--force')
    assert rc == 0 and j['result']['status'] == 'not_found' and j['result']['reason'] == 'incomplete', j


def test_engine_that_answers_another_question():
    """An engine that answers a query with its front page (cats, sunsets, celebrities) loses that whole answer;
    engines with real answers keep everything, also their off-topic stragglers."""
    q = 'Chris Wright Chrysalis BPI chairman portrait'
    assert searx.query_terms(q) == ['bpi', 'chairman', 'chris', 'chrysalis', 'wright']      # "portrait" says nothing
    assert searx.query_terms('Betamax ruling 1981 news broadcast') == ['betamax', 'ruling'], 'a year and "broadcast" fit anything'
    assert searx.query_terms('Howard Johnson restaurant 1965') == ['howard', 'johnson', 'restaurant']
    assert searx.query_terms('1960s diner interior footage') == ['1960s', 'diner', 'interior']
    assert searx.query_terms('1981 1984 news') == ['1981', '1984'], 'numbers count when there is nothing else'
    wrestling = [{'engine': 'dailymotion', 'title': t, 'url': f'https://www.dailymotion.com/video/x{n}'}
                 for n, t in enumerate(['WWF CHAMPIONSHIP WRESTLING - SATURDAY AUGUST 15, 1981 BROADCAST',
                                        'WWF ALL STAR WRESTLING - SATURDAY AUGUST 15, 1981 BROADCAST',
                                        "Cronkite's Last Broadcast", 'TEDDY DAVIS - CHRISTMAS BELLS 1981 12"'])]
    kept, share, off = searx.split_off_query(wrestling, 'Betamax ruling 1981 news broadcast')
    assert off == ['dailymotion'] and kept == [], (share, off)
    feed = [{'engine': 'bing images', 'title': t, 'img_src': f'https://x.example/{n}.jpg', 'url': f'https://x.example/{n}'}
            for n, t in enumerate(['ArtStation - Cat', 'Abstract Cat Paintings On Ca…', 'Nicole Kidman - Wikipedia',
                                   '[1700+] Sunset Sky Backgrounds', 'Jennifer Lawrence Red Carpet', 'Cat Print Art'])]
    real = [{'engine': 'duckduckgo images', 'title': 'Chrysalis co-founder Chris Wright returns to music', 'img_src': 'https://m.example/a.jpg', 'url': 'https://m.example/a'},
            {'engine': 'duckduckgo images', 'title': 'IMG_2231', 'img_src': 'https://m.example/chris-wright-1981.jpg', 'url': 'https://m.example/b'},
            {'engine': 'duckduckgo images', 'title': 'Peter Edge - Sony Music', 'img_src': 'https://m.example/c.jpg', 'url': 'https://m.example/c'},
            {'engine': 'duckduckgo images', 'title': 'A Brief History of Chrysalis Records', 'img_src': 'https://m.example/d.jpg', 'url': 'https://m.example/d'}]
    few = [{'engine': 'wikicommons.images', 'title': 'File:Something else.jpg', 'img_src': 'https://c.example/e.jpg', 'url': 'https://c.example/e'}]
    kept, share, off = searx.split_off_query(feed[:3] + real + feed[3:] + few, q)
    assert off == ['bing images'] and share == {'bing images': [0, 6], 'duckduckgo images': [3, 4], 'wikicommons.images': [0, 1]}, (off, share)
    assert [r['engine'] for r in kept] == ['duckduckgo images'] * 4 + ['wikicommons.images'], 'a small answer is never judged'
    kept, share, off = searx.split_off_query(feed, 'photo picture image')
    assert len(kept) == 6 and off == [], 'a query of vague words only cannot judge anybody'

    import search as S
    assert S.entity_query({'entity': '1981 congressional bill on home video recording, or its Congressional Record introduction',
                           'era': '1981', 'exact_required': True}) == '1981 congressional bill on home video recording'
    assert S.entity_query({'entity': 'Chris Wright, Chrysalis co-founder and BPI chairman', 'era': 'early 1980s preferred',
                           'exact_required': True}) == 'Chris Wright Chrysalis co-founder and BPI chairman 1980s'
    assert S.entity_query({'entity': 'Sony Betamax home video recorder', 'era': '1975-1984', 'exact_required': False}) \
        == 'Sony Betamax home video recorder'
    qs = S.build_queries({'subject': {'entity': 'Period news coverage of the 1981 Betamax appeals ruling', 'era': '1981',
                                      'exact_required': True}, 'search_hints': ['Betamax case 1981 news footage']}, 'image', 3)
    assert qs == ['Betamax case 1981 news', 'Period news coverage of the 1981 Betamax appeals ruling'], qs


# ------------------------------------------------------------------ install helpers
SETTINGS = '''general:
  debug: false   # keep me
search:
  safe_search: 0
  # formats: [html, csv, json, rss]
  formats:
    - html
server:
  port: 8888
  bind_address: "0.0.0.0"
  limiter: true
  secret_key: "ultrasecretkey"  # change me
outgoing:
  request_timeout: 3.0
engines:
  - name: bing images
    engine: bing_images
    shortcut: bii
    disabled: true

  - name: brave.images
    engine: brave
    shortcut: brimg
    # a comment inside the block
    brave_category: images

  - name: giphy
    engine: giphy
    shortcut: gi

  # - name: flickr
  #   engine: flickr
  - name: "google cse images"
    engine: google_cse
    timeout: 3.0
    disabled: true
  - name: youtube
    engine: youtube_noapi
    shortcut: yt
doi_resolvers:
  oadoi.org: 'https://oadoi.org/'
'''


def test_apply_engines_text_edit():
    import apply_engines as AE
    sx = {'images_on': ['bing images', 'brave.images', 'google cse images', 'flickr'], 'images_off': ['giphy'],
          'videos_on': ['youtube'], 'videos_off': ['rumble'],
          'engine_timeouts': {'brave.images': 10, 'google cse images': 15}}
    new, want, missing = AE.plan_edits(SETTINGS, sx, base=True)
    assert sorted(missing) == ['flickr', 'rumble'], 'a commented-out engine and an absent one are reported, not invented'
    assert AE.validate(new, want, missing, sx) == []
    st = AE.engine_states(new)
    assert st['bing images']['disabled'] is False and st['giphy']['disabled'] is True and st['youtube']['disabled'] is False
    assert st['brave.images']['timeout'] == 10 and st['google cse images'] == {'disabled': False, 'inactive': False, 'timeout': 15}
    import yaml
    y = yaml.safe_load(new)
    assert y['server']['port'] == 8888 and y['server']['bind_address'] == '127.0.0.1' and y['server']['limiter'] is False
    assert y['server']['secret_key'] != 'ultrasecretkey' and len(y['server']['secret_key']) == 64
    assert y['search']['formats'] == ['html', 'json', 'csv', 'rss'] and y['outgoing']['request_timeout'] == 3.0
    assert y['doi_resolvers'] == {'oadoi.org': 'https://oadoi.org/'} and y['general']['debug'] is False
    for kept in ('# keep me', '# a comment inside the block', '# - name: flickr', '# formats: [html, csv, json, rss]'):
        assert kept in new, f'comment lost: {kept}'
    again, _w, _m = AE.plan_edits(new, sx, base=True)
    assert again == new, 'a second run must change nothing'
    before = AE.engine_states(SETTINGS)
    changed = sorted(n for n in want if n in before and before[n]['disabled'] != st[n]['disabled'])
    assert changed == ['bing images', 'giphy', 'google cse images'], changed


DDG = '''from searx.network import get

def fetch_vqd(
    query: str,
    params: "OnlineParams",
):
    resp = get(url="https://duckduckgo.com/")
    value = ""
    if resp.status_code == 200:
        value = extr(resp.text, 'vqd="', '"')
    else:
        logger.error("vqd: got HTTP %s from duckduckgo.com", resp.status_code)
    return value


def request(query, params):
    if resp.status_code == 200:
        pass
'''


def test_patch_ddg():
    import patch_ddg as PD
    new, status = PD.patch(DDG)
    assert status == 'patched' and new.count('resp.status_code in (200, 202)') == 1
    assert 'def request(query, params):\n    if resp.status_code == 200:' in new, 'only fetch_vqd is touched'
    compile(new, 'x', 'exec')
    assert PD.patch(new) == (new, 'already')
    assert PD.patch(DDG.replace('== 200', '!= 200'))[1] == 'not_found'
    assert PD.patch('def other():\n    pass\n')[1] == 'not_found'


def test_update_sync_and_blocks():
    import update as U
    new_yaml = 'name: shot_media_finder\ntitle: T\ninclude_in_prompt: true\n'
    inst_yaml = new_yaml + 'skill_improvement:\n  managed: true\n  evidence_handles:\n  - abc\nother_top: 1\n'
    merged = U.keep_block(inst_yaml, new_yaml)
    assert merged == new_yaml + 'skill_improvement:\n  managed: true\n  evidence_handles:\n  - abc\n', merged
    assert U.keep_block(new_yaml, new_yaml) == new_yaml and U.keep_block(inst_yaml, merged) == merged
    src, inst = TMP / 'sync_src', TMP / 'sync_inst'
    (src / 'scripts').mkdir(parents=True)
    inst.mkdir()
    (src / 'SKILL.md').write_text('new', encoding='utf-8')
    (src / 'skill.yaml').write_text(new_yaml, encoding='utf-8')
    (src / 'scripts' / 'a.py').write_text('a2', encoding='utf-8')
    (inst / 'SKILL.md').write_text('old edited here', encoding='utf-8')
    (inst / 'skill.yaml').write_text(inst_yaml, encoding='utf-8')
    (inst / 'gone.py').write_text('x', encoding='utf-8')
    (inst / 'LOCAL_NOTES.md').write_text('mine', encoding='utf-8')
    (inst / '.write-lock').write_text('', encoding='utf-8')
    old = {'SKILL.md': 'sha-of-old', 'skill.yaml': 'y', 'gone.py': 'z'}
    assert U.local_edits(inst, old) == ['SKILL.md', 'gone.py', 'skill.yaml']
    written, removed = U.sync(src, inst, old, U.manifest(src))
    assert sorted(written) == ['SKILL.md', 'scripts/a.py', 'skill.yaml'] and removed == ['gone.py']
    assert (inst / 'SKILL.md').read_text(encoding='utf-8') == 'new' and (inst / 'LOCAL_NOTES.md').exists()
    assert (inst / '.write-lock').exists() and 'skill_improvement:' in (inst / 'skill.yaml').read_text(encoding='utf-8')
    assert '.write-lock' not in U.manifest(inst)
    assert U.local_edits(inst, U.manifest(src)) == [], 'a skill_improvement block added by Muse is not a local edit'


def test_update_with_git():
    if not shutil.which('git'):
        return 'SKIP: git not found'
    repo, inst, st = TMP / 'repo', TMP / 'installed', TMP / 'state_update'
    (repo / 'scripts').mkdir(parents=True)
    env = dict(os.environ, SMF_STATE=str(st), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)

    def git(*a):
        p = subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                            '-c', 'core.autocrlf=false', *a], capture_output=True, text=True, env=env)
        assert p.returncode == 0, p.stderr
        return p.stdout.strip()

    (repo / 'SKILL.md').write_text('# v1\n', encoding='utf-8')
    (repo / 'skill.yaml').write_text('name: shot_media_finder\n', encoding='utf-8')
    (repo / 'scripts' / 'old.py').write_text('1\n', encoding='utf-8')
    git('init', '-q', '-b', 'main')
    git('add', '-A')
    git('commit', '-q', '-m', 'v1')
    sha1 = git('rev-parse', 'HEAD')
    common = ['--repo', repo, '--install', inst, '--no-fetch']
    rc, j = cli('update.py', 'check', *common, env=env)
    assert rc == 0 and j['installed_commit'] is None and 'SKILL.md' in j['differs_from_target'], j
    rc, j = cli('update.py', 'apply', *common, '--skip-tests', '--no-post', env=env)
    assert rc == 0 and j['installed_commit'] == sha1 and (inst / 'scripts' / 'old.py').exists(), j
    assert cli('update.py', 'apply', *common, '--skip-tests', '--no-post', env=env)[1].get('up_to_date') is True
    # Muse edits SKILL.md in place and adds its block; the repository moves on
    (inst / 'SKILL.md').write_text('# v1 improved on the machine\n', encoding='utf-8')
    (inst / 'skill.yaml').write_text('name: shot_media_finder\nskill_improvement:\n  managed: true\n', encoding='utf-8')
    (repo / 'SKILL.md').write_text('# v2\n', encoding='utf-8')
    (repo / 'scripts' / 'old.py').unlink()
    (repo / 'scripts' / 'new.py').write_text('2\n', encoding='utf-8')
    (repo / 'requirements.txt').write_text('x\n', encoding='utf-8')
    git('add', '-A')
    git('commit', '-q', '-m', 'v2')
    sha2 = git('rev-parse', 'HEAD')
    rc, j = cli('update.py', 'check', *common, env=env)
    assert rc == 0 and j['up_to_date'] is False and j['local_edits'] == ['SKILL.md'], j
    assert {(c['status'], c['file']) for c in j['changed']} == {('M', 'SKILL.md'), ('D', 'scripts/old.py'), ('A', 'scripts/new.py'),
                                                                 ('A', 'requirements.txt')}, j['changed']
    assert j['needs'] == {'requirements': True, 'engines': False, 'searxng_patch': False}
    # a shot in progress blocks the update
    C.write_json(st / 'active.json', {'shot_id': 'busy_shot', 'heartbeat': time.time()})
    rc, j = cli('update.py', 'apply', *common, '--skip-tests', '--no-post', env=env)
    assert rc == 5 and j['error'] == 'shot_in_progress', j
    (st / 'active.json').unlink()
    rc, j = cli('update.py', 'apply', *common, '--skip-tests', '--no-post', env=env)
    assert rc == 0 and j['installed_commit'] == sha2 and j['from_commit'] == sha1, j
    assert (inst / 'SKILL.md').read_text(encoding='utf-8') == '# v2\n' and not (inst / 'scripts' / 'old.py').exists()
    assert 'skill_improvement:' in (inst / 'skill.yaml').read_text(encoding='utf-8')
    saved = j['local_edits_saved']
    assert saved and pathlib.Path(saved[0]).read_text(encoding='utf-8') == '# v1 improved on the machine\n'
    # a version whose own tests fail is never installed
    (repo / 'tests').mkdir()
    (repo / 'tests' / 'selftest.py').write_text('import sys\nsys.exit(1)\n', encoding='utf-8')
    (repo / 'SKILL.md').write_text('# v3 broken\n', encoding='utf-8')
    git('add', '-A')
    git('commit', '-q', '-m', 'v3')
    rc, j = cli('update.py', 'apply', *common, '--no-post', env=env)
    assert rc == 1 and j['error'] == 'tests_failed', j
    assert (inst / 'SKILL.md').read_text(encoding='utf-8') == '# v2\n' and (st / 'installed_commit').read_text().strip() == sha2


# ------------------------------------------------------------------ pictures (Pillow, numpy)
def _noise(w, h, seed=1):
    import random
    from PIL import Image
    rnd = random.Random(seed)
    return Image.frombytes('L', (w, h), bytes(rnd.getrandbits(8) for _ in range(w * h))).convert('RGB')


def test_pictures():
    try:
        import numpy  # noqa: F401
        from PIL import Image
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    from smflib import sheets, stills
    cfg = C.config()
    sharp = _noise(1200, 900)
    p = TMP / 'sharp.png'
    sharp.save(p)
    e = stills.effective(p)
    assert e['up_factor'] == 1.0 and e['eff_short'] == 900 and stills.effective_reject(e, cfg) is None, e
    up = _noise(300, 225, 2).resize((1200, 900), Image.LANCZOS)
    p2 = TMP / 'upscaled.png'
    up.save(p2)
    e2 = stills.effective(p2)
    assert e2['up_factor'] >= 2.5 and e2['eff_short'] <= 360, e2
    assert stills.effective_reject(dict(e2, eff_short=300), cfg).startswith('EFFECTIVE_RESOLUTION_TOO_LOW')
    big = _noise(500, 375, 3).resize((4000, 3000), Image.BICUBIC)
    p3 = TMP / 'big_upscaled.jpg'
    big.save(p3, quality=92)
    e3 = stills.effective(p3)
    assert e3['eff_short'] <= 760, f'a 4000 px upscale of a 500 px picture must not count as 4000 px: {e3}'
    shot = {'subject': {'entity_type': 'object'}}
    assert stills.native_reject(shot, 300, 200, cfg).startswith('NATIVE_RESOLUTION_TOO_LOW')
    assert stills.native_reject(shot, 1600, 1200, cfg) is None and stills.native_reject(shot, None, 5, cfg) == 'NATIVE_RESOLUTION_UNKNOWN'
    doc = {'subject': {'entity_type': 'document'}}
    assert stills.native_reject(doc, 1000, 700, cfg).startswith('DOCUMENT_RESOLUTION_TOO_LOW')
    assert stills.native_reject(doc, 1300, 900, cfg) is None and stills.is_document({'doc_quote': 'x'})
    # same picture, other size and compression → same hash; another picture → far away
    a = sheets.dhash(sharp)
    small = sharp.resize((320, 240), Image.LANCZOS)
    buf = TMP / 'small.jpg'
    small.save(buf, quality=70)
    assert sheets.hamming(a, sheets.dhash(Image.open(buf))) <= cfg['image']['same_image_hamming']
    grad = Image.linear_gradient('L').resize((640, 480)).convert('RGB')
    assert sheets.hamming(sheets.dhash(grad), sheets.dhash(grad.resize((200, 150)))) <= cfg['image']['thumb_dup_hamming']
    assert sheets.hamming(a, sheets.dhash(grad)) > cfg['image']['same_image_hamming']
    paths = sheets.sheets([(sharp, f'c{n}', n == 3) for n in range(14)] + [(None, 'gone', False)], TMP / 'sheet', 4, 12)
    assert len(paths) == 2 and Image.open(paths[0]).size == (1280, 3 * (180 + sheets.LABEL_H))
    assert Image.open(paths[1]).size == (1280, 180 + sheets.LABEL_H)


# ------------------------------------------------------------------ image lane, end to end, against a local fake SearXNG
def _blocks(w, h, seed, detail=True):
    """A picture with large random blocks (stable hash) and, when detail is on, fine grain (real sharpness)."""
    import random
    from PIL import Image, ImageChops
    rnd = random.Random(seed)
    base = Image.frombytes('L', (16, 12), bytes(rnd.getrandbits(8) for _ in range(192))).resize((w, h), Image.NEAREST)
    if detail:
        grain = Image.frombytes('L', (w, h), bytes(rnd.getrandbits(6) for _ in range(w * h)))
        base = ImageChops.add(base, grain, scale=1.3)
    return base.convert('RGB')


def _jpeg(im, q=90):
    import io
    b = io.BytesIO()
    im.save(b, 'JPEG', quality=q)
    return b.getvalue()


def test_image_lane_end_to_end():
    try:
        import numpy  # noqa: F401
        from PIL import Image
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import http.server
    import threading
    close_active()
    files = {}
    a = _blocks(1600, 1200, 11)
    files['/img/a.jpg'], files['/img/a_t.jpg'] = _jpeg(a), _jpeg(a.resize((320, 240)))
    files['/img/a_copy.jpg'], files['/img/a_copy_t.jpg'] = _jpeg(a.resize((1400, 1050)), 80), _jpeg(a.resize((300, 225)), 75)
    c = _blocks(200, 150, 12).resize((1200, 900), Image.LANCZOS)                 # an upscale: big on disk, little detail
    files['/img/c.jpg'], files['/img/c_t.jpg'] = _jpeg(c), _jpeg(c.resize((320, 240)))
    files['/img/d.jpg'], files['/img/d_t.jpg'] = _jpeg(_blocks(1600, 1200, 13)), _jpeg(_blocks(320, 240, 14))   # another picture
    e = _blocks(300, 200, 15)
    files['/img/e.jpg'], files['/img/e_t.jpg'] = _jpeg(e), _jpeg(e.resize((150, 100)))
    g = _blocks(1500, 1000, 16)
    files['/img/g_og.jpg'], files['/img/g_t.jpg'] = _jpeg(g), _jpeg(g.resize((300, 200)))
    seen_queries = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            base = f'http://127.0.0.1:{self.server.server_address[1]}'
            path = self.path.split('?')[0]
            if path == '/search':
                seen_queries.append(self.path)
                rows = [('A den', 'a.jpg', 'a_t.jpg', 'google images'), ('A den again', 'a_copy.jpg', 'a_copy_t.jpg', 'bing images'),
                        ('Upscaled', 'c.jpg', 'c_t.jpg', 'bing images'), ('Other picture', 'd.jpg', 'd_t.jpg', 'bing images'),
                        ('Tiny', 'e.jpg', 'e_t.jpg', 'duckduckgo images'), ('No thumb', 'f.jpg', 'f_t.jpg', 'duckduckgo images'),
                        ('Via page', 'g_gone.jpg', 'g_t.jpg', 'google images')]
                body = json.dumps({'results': [
                    {'engine': eng, 'title': t, 'img_src': f'{base}/img/{full}', 'thumbnail_src': f'{base}/img/{th}',
                     'url': f'{base}/page/{full[0]}'} for t, full, th, eng in rows] + [
                    # the thumbnail of a video: never offered, and so never asked for
                    {'engine': 'bing images', 'title': 'Den tour', 'thumbnail_src': f'{base}/img/a_t.jpg',
                     'img_src': 'https://i.ytimg.com/vi/AAAAAAAAAAA/maxresdefault.jpg',
                     'url': 'https://www.youtube.com/watch?v=AAAAAAAAAAA'}],
                    'unresponsive_engines': [['brave.images', 'timeout']]}).encode()
                ctype = 'application/json'
            elif path == '/page/g':
                body, ctype = f'<html><head><meta property="og:image" content="{base}/img/g_og.jpg"></head></html>'.encode(), 'text/html'
            elif path in files:
                body, ctype = files[path], 'image/jpeg'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        st_dir = TMP / 'state_e2e'
        st_dir.mkdir()
        (st_dir / 'config.local.yml').write_text(
            f'searxng:\n  url: "http://127.0.0.1:{srv.server_address[1]}"\nresult:\n  min_media: 1\n', encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_e2e'))
        sid = 'e2e_s01'
        shot = dict(SHOT, shot_id=sid, allowed_sources=['press_photo'], search_hints=['1980s den stereo photo'])
        assert cli('shot.py', 'begin', '--shot', shot_file(shot), env=env)[0] == 0
        rc, j = cli('search.py', '--lane', 'image', env=env)
        assert rc == 0 and j['new_candidates'] == 7 and j['unresponsive_engines'] == {'brave.images': 'timeout'}, j
        assert j['dropped'].get('video_thumbnail') == 1, j['dropped']
        assert j['group'] == 'web' and 'engines=google+images%2Cbing+images' in seen_queries[0], seen_queries[:1]
        assert j['kept_per_engine'] == {'google images': 2, 'bing images': 3, 'duckduckgo images': 2}, j
        state = C.read_json(st_dir / 'shots' / sid / 'state.json')
        ids = {c['title']: cid for cid, c in state['cands'].items()}
        rc, j = cli('image_thumbs.py', env=env)
        assert rc == 0 and (j['thumbnails'], j['failed'], j['duplicates_removed']) == (5, 1, 1), j
        # why the one thumbnail did not come is said, in the answer and in the candidate
        assert j['failed_why'] == {f'127.0.0.1:{srv.server_address[1]}: HTTP 404': 1}, j['failed_why']
        assert C.read_json(st_dir / 'shots' / sid / 'state.json')['cands'][ids['No thumb']]['reject_reason'] == 'thumbnail_failed:HTTP 404'
        assert Image.open(j['sheets'][0]).size[0] == 1280 and ids['A den again'] not in [c['id'] for c in j['candidates']]
        keep = [ids[t] for t in ('A den', 'Upscaled', 'Other picture', 'Tiny', 'Via page')]
        rc, j = cli('shot.py', 'shortlist', '--lane', 'image', '--keep', ','.join(keep), env=env)
        assert rc == 0 and j['shortlisted'] == keep, j
        rc, j = cli('image_full.py', env=env)
        got = {r['id']: r for r in j['images']}
        assert rc == 0 and sorted(j['passed']) == sorted([ids['A den'], ids['Via page']]), j
        assert got[ids['Upscaled']]['reject_reason'].startswith('EFFECTIVE_RESOLUTION_TOO_LOW'), got[ids['Upscaled']]
        assert got[ids['Other picture']]['reject_reason'].startswith('FULL_IMAGE_DIFFERS_FROM_THUMBNAIL')
        assert got[ids['Tiny']]['reject_reason'].startswith('NATIVE_RESOLUTION_TOO_LOW:300x200')
        assert got[ids['Via page']]['fetched_from'] == 'og:image' and got[ids['A den']]['eff_short'] == 1200
        assert Image.open(got[ids['A den']]['view']).size == (1280, 960)
        # a blocked picture stays blocked: it is not fetched again and cannot be judged in
        rc, j = cli('image_full.py', '--cand', ids['Tiny'], env=env)
        assert rc == 1 and j['error'] == 'nothing_to_confirm', j
        rc, j = cli('shot.py', 'judge', '--cand', ids['Upscaled'], '--stage', 'full', '--nf', 1, '--fi', 1, '--eq', 1, '--tf', 1,
                    '--usable-as', 'evidence', env=env)
        assert rc == 1 and j['error'] == 'candidate_blocked'
        rc, j = cli('shot.py', 'judge', '--cand', ids['Via page'], '--stage', 'full', '--nf', .5, '--fi', .9, '--eq', .8, '--tf', .9,
                    '--usable-as', 'representative', '--ai-imagery', 'no', '--obs', 'wrong room', env=env)
        assert rc == 0 and not j['verdict']['accepted'] and not j['stop_lane']
        den = ['--cand', ids['A den'], '--stage', 'full', '--nf', .9, '--fi', .85, '--eq', .8, '--tf', .9,
               '--usable-as', 'representative', '--crop169', 'yes', '--obs', 'den with a stereo rack']
        rc, j = cli('shot.py', 'judge', *den, env=env)
        assert rc == 1 and j['error'] == 'ai_imagery_unanswered', 'a picture is not scored before the judge said whether it is AI imagery'
        rc, j = cli('shot.py', 'judge', *den, '--ai-imagery', 'no', env=env)
        assert rc == 0 and j['verdict']['accepted'] and j['stop_lane'], j
        done = cli('shot.py', 'finish', env=env)[1]
        r = done['result']
        assert r['status'] == 'image' and r['lanes']['image'] == 'found' and r['media']['width'] == 1600, r
        assert done['answer'] == {'shot_id': r['shot_id'], 'found': True, 'status': 'image', 'wanted': 1, 'count': 1,
                                  'complete': True, 'stopped_by': 'enough', 'media': [r['media']]}, \
            'the short answer: the chosen media as a list, no reason (a shot given as a file has no number)'
        assert pathlib.Path(r['media']['file']).read_bytes() == files['/img/a.jpg'], 'the delivered file is the original, byte for byte'
        assert r['search']['image']['unresponsive_engines'] == ['brave.images']
        assert {x['cand_id'] for x in r['rejected']} >= {ids['Upscaled'], ids['Tiny'], ids['Other picture'], ids['A den again']}
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ video lane, end to end, with stand-in tools
def test_video_lane_end_to_end():
    """Every video script in order, with tests/fakes standing in for yt-dlp, ffmpeg and ffprobe.
    This checks the plumbing (arguments, state, gates); it says nothing about the real tools."""
    try:
        import yaml
        from PIL import Image
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import http.server
    import io
    import threading
    close_active()
    sprite = io.BytesIO()
    Image.new('RGB', (960, 540), (40, 120, 200)).save(sprite, 'JPEG')
    vtt_text = ('WEBVTT\n\n00:02:05.000 --> 00:02:08.000\nthis cassette deck was the showroom star\n\n'
                '00:08:00.000 --> 00:08:03.000\nthanks for watching\n')

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split('?')[0]
            if path == '/search':
                body = json.dumps({'results': [
                    {'engine': 'google videos', 'url': 'https://www.youtube.com/watch?v=BLOCKEDVID1', 'title': 'stereo', 'length': '4:00'},
                    {'engine': 'youtube', 'url': 'https://www.youtube.com/watch?v=GOODVIDEO01', 'author': 'Archive Films',
                     'title': '1983 hi-fi showroom tour cassette deck stereo', 'length': '10:00'},
                    {'engine': 'youtube', 'url': 'https://www.youtube.com/watch?v=SHORTVIDEO1', 'title': 'blink', 'length': '0:03'}],
                    'unresponsive_engines': []}).encode()
                ctype = 'application/json'
            elif path.startswith('/sb/'):
                body, ctype = sprite.getvalue(), 'image/jpeg'
            elif path == '/subs.vtt':
                body, ctype = vtt_text.encode(), 'text/vtt'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        st_dir, fakes, log = TMP / 'state_video', ROOT / 'tests' / 'fakes', TMP / 'fake_calls.log'
        st_dir.mkdir()
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': base}, 'ytdlp': {'pace_s': 0}, 'result': {'min_media': 1},
            'tools': {'ytdlp': [sys.executable, str(fakes / 'fake_ytdlp.py')],
                      'ffmpeg': [sys.executable, str(fakes / 'fake_ff.py'), 'ffmpeg'],
                      'ffprobe': [sys.executable, str(fakes / 'fake_ff.py'), 'ffprobe']}}), encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_video'), SMF_FAKE_BASE=base, SMF_FAKE_LOG=str(log))
        sid = 'vid_s01'
        assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['youtube_real'])), env=env)[1]['lanes'] == ['video']
        # as if another shot of the plan already had a later stretch of the video this shot will read
        state_file = st_dir / 'shots' / sid / 'state.json'
        C.write_json(state_file, dict(C.read_json(state_file), used_elsewhere=[
            {'shot_id': 'other_s01', 'same_unit': False, 'kind': 'video', 'key': 'yt:GOODVIDEO01', 'in_s': 300.0, 'out_s': 306.0}]))

        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and j['new_candidates'] == 2 and j['dropped'] == {'duplicate': 2, 'too_short': 2}, j   # two queries, same answer
        good, bad = j['candidates'][0]['id'], j['candidates'][1]['id']
        assert j['candidates'][0]['title'].startswith('1983 hi-fi'), 'the title that shares words with the shot is read first'
        # the number of videos is when to search again, not a limit of the shot
        assert 'when 6 videos were read and nothing is ready, search the next round' in j['next'], j['next']

        rc, j = cli('video_meta.py', env=env)                       # no --cand: the first of the reading order
        v = j['videos'][0]
        assert rc == 0 and v['id'] == good and v['rejected'] is None and v['max_height'] == 1080, j
        assert j['search_again_after'] == 6 and 'something being done' in j['next'], j
        assert v['used_in_other_shots'] == [{'shot_id': 'other_s01', 'in_s': 300.0, 'out_s': 306.0}], v
        assert v['coarse'] == {'mode': 'storyboard', 'step_s': 5.0} and v['subtitles'] == 'manual' and v['upload_date'] == '2019-03-04'

        rc, j = cli('video_subs.py', '--cand', good, '--terms', 'cassette deck,turntable', env=env)
        assert rc == 0 and j['cues'] == 2 and j['spans'] == [{'a': 115.0, 'b': 135.0, 'label': '1:55-2:15'}], j

        rc, j = cli('video_coarse.py', '--cand', good, env=env)
        assert rc == 0 and j['mode'] == 'storyboard' and j['step_s'] == 5.0 and len(j['sheets']) == 6 and not j['sparse'], j
        assert Image.open(j['sheets'][0]).size == (1600, 4 * 202)
        rc, j = cli('video_coarse.py', '--cand', good, '--spans', '100-200', env=env)
        assert rc == 0 and len(j['sheets']) == 2, j                 # 21 cells

        rc, j = cli('video_fine.py', '--cand', good, env=env)
        assert rc == 1 and j['error'] == 'no_windows'
        rc, j = cli('shot.py', 'judge', '--cand', good, '--stage', 'coarse', '--windows', '120-140', env=env)
        assert rc == 0 and j['next'] == f'video_fine.py --cand {good} --window 120.0-140.0', j
        rc, j = cli('video_fine.py', '--cand', good, env=env)
        sec = j['sections'][0]
        assert rc == 0 and (sec['t0'], sec['t1'], sec['cuts']) == (117.0, 143.0, [132.5]), j
        assert sec['takes'] == [[117.0, 132.5, 15.5], [132.5, 143.0, 10.5]] and pathlib.Path(sec['sheets'][0]).exists()

        final = ['--stage', 'final', '--nf', .9, '--fi', .85, '--eq', .8, '--tf', .9, '--usable-as', 'representative',
                 '--source-kind', 'original', '--ai-imagery', 'no', '--obs', 'showroom shelf of cassette decks']
        rc, j = cli('video_clip.py', '--cand', good, env=env)
        assert rc == 1 and j['error'] == 'not_accepted'
        assert cli('shot.py', 'judge', '--cand', good, '--in', 126, '--out', 135, *final, env=env)[1]['error'] == 'cut_inside_take'
        rc, j = cli('shot.py', 'judge', '--cand', good, '--in', 120, '--out', 127, *final, env=env)
        assert rc == 0 and j['verdict']['accepted'] and j['verdict']['usable_s'] == 7.0, j
        rc, j = cli('video_clip.py', '--cand', good, env=env)
        assert rc == 0 and j['height'] == 1080 and j['stop_lane'] is True and j['fallback'] is None, j

        rc, j = cli('video_meta.py', '--cand', bad, env=env)
        assert rc == 0 and j['videos'][0]['error'] == 'source_blocked' and j['youtube_blocked'] is True, j
        assert C.read_json(st_dir / 'yt_block.json')['until'] > time.time(), 'a bot check starts the cooldown'

        finished = cli('shot.py', 'finish', env=env)[1]
        r = finished['result']
        assert r['status'] == 'video' and r['lanes'] == {'video': 'found', 'image': 'not_allowed'}, r
        # how the shot's YouTube calls were answered: the metadata of one video, its section and its clip without a
        # login; the metadata of the other not at all, the bot check refusing both clients
        assert r['youtube'] == {'calls': 4, 'without_login': 3, 'with_login': 0, 'through_proxy': 0, 'not_answered': 1,
                                'bot_checks': 2}, r['youtube']
        assert finished['answer']['youtube'] == r['youtube'], finished['answer']
        m = r['media']
        assert m['key'] == 'yt:GOODVIDEO01@120.0-127.0' and m['uploader'] == 'Archive Films' and m['source_kind'] == 'original', m
        assert pathlib.Path(m['file']).name == 'clip.mp4' and pathlib.Path(m['file']).stat().st_size == 20000
        assert any(x['cand_id'] == bad and x['reason'] == 'YOUTUBE_BLOCKED' for x in r['rejected'])

        calls = [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()]
        dl = [c for c in calls if '--download-sections' in c]
        assert [c[c.index('--download-sections') + 1] for c in dl] == ['*117.00-143.00', '*120.00-127.00'], dl
        assert all('--force-keyframes-at-cuts' in c for c in dl)
        assert 'height<=480' in dl[0][dl[0].index('-f') + 1] and 'height<=1080' in dl[1][dl[1].index('-f') + 1]
        meta = [c for c in calls if '-J' in c]
        assert sum(1 for c in meta if c[-1].endswith('GOODVIDEO01')) == 1, 'metadata is fetched once per video, then read from the cache'
        refused = [c for c in meta if c[-1].endswith('BLOCKEDVID1')]        # the default clients, then each fallback client
        assert len(refused) == 2 and 'youtube:player_client=web_embedded' in refused[1] and len(meta) == 3, meta
    finally:
        srv.shutdown()


# A request that brings its own candidates, in the shape such requests come in: a table of the links first, then the
# request itself inside a code fence. (Written for this test; no real shot or video is in it.)
REQUEST = '''# Shot giv_s01 — candidates + prompt

## Candidates (tier ≤ 5 min)
| # | Title | URL | Basis |
|---|---|---|---|
| 1 | Showroom tour | https://www.youtube.com/watch?v=FIRSTVIDEO1 | Transcript |
| 9 | Only in the table | https://www.youtube.com/watch?v=TABLEONLY01 | Title only |

## Prompt for Muse

```
You are selecting ONE real-footage clip (about 5.5 seconds usable) for documentary shot giv_s01.

NARRATION: "A blank C-ninety beside a two-door cassette deck in the den."
SHOT IDEA: Slow drift past a lamp-lit stereo stack.

HARD REQUIREMENTS (fail any = reject the segment):
H1. An analog cassette deck is in frame. NOT a CD player.
H2. Landscape frame. No vertical video.

SOFT PREFERENCES (score 0–2 each, max 6):
S1. Warm lamp light.
S2. Slow camera move.
S3. No people in frame.

PROCEDURE:
- Review the candidates IN ORDER. Where a range is given, read ONLY that range first.
- STOP as soon as a candidate passes H1–H2 AND scores ≥ 4/6 with S1 ≥ 1. Do not review the rest.
- If none passes H1–H2, answer NOT FOUND.
- Output at most ONE media for this shot.

CANDIDATES:
1. https://www.youtube.com/watch?v=FIRSTVIDEO1 — showroom tour, 1983 — range: 02:00–02:20 first ("this cassette deck"), then 00:10–00:25; skip 05:00–05:30 (host talks)
2. https://youtu.be/SECONDVID02 — hi-fi shop walk — range: full (10:00); S2 max 1
3. https://www.youtube.com/watch?v=FIRSTVIDEO1 — the same video once more — range: full
4. https://www.dailymotion.com/video/x8abcde — on a site the video steps cannot read — range: full
5. https://www.youtube.com/shorts/SHORTVIDEO1 — an upright short — range: full
6. https://www.youtube.com/watch?v=THIRDVIDEO3 — long demo — range: 01:00–03:00 (the demo part), then 12:00–12:20
RESERVE (only if 1–6 all fail): https://www.youtube.com/watch?v=RESERVEVID1 — another tour — ranges: 0:30–0:45, 1:10–1:20

OUTPUT FORMAT (JSON):
{"shot_id": "giv_s01", "result": "FOUND" | "NOT FOUND", "chosen": {"url": "...", "in": "mm:ss.s"}}
```
'''


def test_request_that_brings_its_own_candidates():
    """A request that lists the videos to look at: nothing is searched, the videos are read in the request's order
    at the stretches it names, every rule of the request is answered at the final judgement, the request's bar is
    the stop, and the result says what the request asked back. The skill's own floors stay in force."""
    try:
        import yaml
        from PIL import Image
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import http.server
    import io
    import threading
    from smflib import given

    # ---- reading the request
    r = given.parse(REQUEST)
    c = r['candidates']
    assert r['shot_id'] == 'giv_s01' and r['want'] == 1, r
    assert [x['no'] for x in c] == ['1', '2', '3', '4', '5', '6', 'R1'], [x['no'] for x in c]
    assert not any('TABLEONLY' in x['url'] for x in c), 'the list starts at the last CANDIDATES line, not at the table'
    assert (c[0]['look'], c[0]['avoid'], c[0]['whole']) == ([[120.0, 140.0], [10.0, 25.0]], [[300.0, 330.0]], False), c[0]
    assert c[0]['title'] == 'showroom tour, 1983' and c[0]['note'].startswith('showroom tour, 1983 — range: 02:00'), c[0]
    assert (c[1]['look'], c[1]['whole']) == ([], True) and c[5]['look'] == [[60.0, 180.0], [720.0, 740.0]], (c[1], c[5])
    assert c[6]['reserve'] and c[6]['look'] == [[30.0, 45.0], [70.0, 80.0]] and not any(x['reserve'] for x in c[:6]), c[6]
    assert [h['id'] for h in r['hard']] == ['H1', 'H2'] and [(s['id'], s['max']) for s in r['soft']] == [
        ('S1', 2), ('S2', 2), ('S3', 2)], (r['hard'], r['soft'])
    assert {k: r['stop'][k] for k in ('bar', 'of', 'needs')} == {'bar': 4, 'of': 6, 'needs': {'S1': 1}}, r['stop']
    assert r['shot']['dur'] == 5.5 and r['shot']['narration'].startswith('A blank C-ninety') \
        and r['shot']['truth_class'] == 'representative', r['shot']
    # other ways of writing it: "not violated" is a point at least, a line without a number gets one, a link alone
    # is a candidate named in full, and a request without S rules names no bar
    r2 = given.parse('For shot ab_c1.\nS5. No checkout.\nS6. Clean.\nSTOP when it scores >= 3/4 with S5 not violated.\n'
                     'https://vimeo.com/111\n- https://vimeo.com/222 0:05-0:15, avoid 0:20 to 0:30\n')
    assert r2['stop']['bar'] == 3 and r2['stop']['needs'] == {'S5': 1} and r2['shot_id'] == 'ab_c1', r2
    assert [(x['no'], x['whole'], x['look'], x['avoid']) for x in r2['candidates']] == [
        ('1', True, [], []), ('2', False, [[5.0, 15.0]], [[20.0, 30.0]])], r2['candidates']
    assert given.parse('H1. A deck.\n1. https://vimeo.com/111 — x — range: full')['stop'] is None
    assert given.parse('Find a clip for shot ab_c1.\nH1. A deck.')['candidates'] == []
    # a line further down that begins with "Candidates" heads no list; "stop before 0:20" on a candidate's line is no
    # stop rule (its link holds the slash); the word after "shot" is an id only when it looks like one
    r3 = given.parse('Pick a clip for the second shot two-door deck, shot b7_u1_s2.\nS1. Warm light.\nCANDIDATES:\n'
                     '1. https://vimeo.com/111 — a demo — range: 0:03–0:19 (stop before 0:20; 1/2 of it is talk)\n'
                     'Candidates that fail every rule are left out of the answer.\n')
    assert r3['shot_id'] == 'b7_u1_s2' and len(r3['candidates']) == 1 and r3['stop'] is None, r3
    assert r3['candidates'][0]['look'] == [[3.0, 19.0]] and not r3['candidates'][0]['whole'], r3['candidates']
    g = given.state(r, [], [])
    said, refusal = given.check(g, 'H1=y H2=n, S1=2;S2=0 s3:1')
    assert refusal is None and said['hard'] == {'H1': True, 'H2': False} and said['failed'] == ['H2'] \
        and (said['soft_total'], said['soft_max'], said['bar']) == (3, 6, 4), said
    assert given.check(g, 'H1=y,H2=y,S1=2')[1]['missing'] == ['S2', 'S3']
    assert given.check(g, 'H1=y', need_all=False)[0]['hard'] == {'H1': True}
    assert given.reaches(g, given.check(g, 'H1=y,H2=y,S1=0,S2=2,S3=2')[0], True) is False, 'S1 ≥ 1 is part of the stop'
    assert given.reaches(g, given.check(g, 'H1=y,H2=y,S1=1,S2=2,S3=1')[0], True) is True
    assert given.reaches(g, given.check(g, 'H1=y,H2=y,S1=2,S2=2,S3=2')[0], False) is False, 'a take that is not accepted'

    # ---- a shot opened with the request
    close_active()
    sprite = io.BytesIO()
    Image.new('RGB', (960, 540), (40, 120, 200)).save(sprite, 'JPEG')

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if not self.path.startswith('/sb/'):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'image/jpeg')
            self.send_header('Content-Length', str(len(sprite.getvalue())))
            self.end_headers()
            self.wfile.write(sprite.getvalue())

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        st_dir, fakes, log = TMP / 'state_given', ROOT / 'tests' / 'fakes', TMP / 'fake_calls_given.log'
        st_dir.mkdir()
        # three media per shot is the shipped default: the request's "ONE" counts, not the default
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': 'http://127.0.0.1:9'}, 'ytdlp': {'pace_s': 0}, 'result': {'min_media': 3},
            'tools': {'ytdlp': [sys.executable, str(fakes / 'fake_ytdlp.py')],
                      'ffmpeg': [sys.executable, str(fakes / 'fake_ff.py'), 'ffmpeg'],
                      'ffprobe': [sys.executable, str(fakes / 'fake_ff.py'), 'ffprobe']}}), encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_given'), SMF_FAKE_BASE=base, SMF_FAKE_LOG=str(log))
        req = TMP / 'giv_request.md'
        req.write_text(REQUEST, encoding='utf-8')
        empty = TMP / 'giv_empty.md'
        empty.write_text('Find a clip for shot giv_s01.\nH1. A cassette deck is in frame.\n', encoding='utf-8')
        sid = 'giv_s01'
        shot = shot_file(dict(SHOT, shot_id=sid))            # its plan allows pictures too: only the video lane runs

        rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='giv_other')), '--given', req, env=env)
        assert rc == 1 and j['error'] == 'request_is_for_another_shot' and j['request_shot_id'] == sid, j
        rc, j = cli('shot.py', 'begin', '--shot', shot, '--given', empty, env=env)
        assert rc == 1 and j['error'] == 'no_candidates_in_request', j
        rc, j = cli('shot.py', 'begin', '--shot', shot, '--given', TMP / 'no_such_file.md', env=env)
        assert rc == 1 and j['error'] == 'request_unreadable', j

        rc, j = cli('shot.py', 'begin', '--shot', shot, '--given', req, env=env)
        assert rc == 0 and j['lanes'] == ['video'] and j['media_wanted'] == 1, j
        assert [(x['id'], x['no']) for x in j['candidates']] == [('v01', '1'), ('v02', '2'), ('v03', '6'), ('v04', 'R1')], j['candidates']
        assert j['candidates'][3]['reserve'] is True and j['candidates'][1]['look_first'] == 'the whole video', j['candidates']
        assert [(x['no'], x['why']) for x in j['not_taken']] == [('3', 'named_twice'), ('4', 'host_not_allowed'),
                                                                 ('5', 'vertical_short')], j['not_taken']
        assert j['clock']['limit_s'] == 360, 'four candidates at 90 s each, above the 300 s of a standard video shot'
        b = j['brief']['request']
        assert list(b['hard_rules']) == ['H1', 'H2'] and b['soft_scale'] == '0 to 2 each, 6 at most', b
        assert b['stop_when'] == 'a take that is accepted, with S ≥ 4 of 6 and S1 ≥ 1', b
        assert b['judge_with'] == '--rules H1=y|n,H2=y|n,S1=0..2,S2=0..2,S3=0..2' and 'STOP as soon' in b['stop_said'], b
        assert j['next'].startswith('video_meta.py --cand v01'), j['next']

        # nothing is searched, no candidate is put ahead or dismissed with the rest, and finish asks for the list
        for lane in ('video', 'image'):
            rc, j = cli('search.py', '--lane', lane, env=env)
            assert rc == 1 and j['error'] == 'candidates_were_given' and 'video_meta.py --cand v01' in j['hint'], j
        rc, j = cli('shot.py', 'shortlist', '--lane', 'video', '--reject-rest', 'OFF_INTENT', env=env)
        assert rc == 1 and j['error'] == 'candidates_were_given', j
        rc, j = cli('shot.py', 'finish', env=env)
        assert rc == 1 and j['error'] == 'work_left' and len(j['todo']) == 1, j
        assert '4 candidates of the request were not looked at' in j['todo'][0] and 'search.py' not in j['todo'][0], j['todo']

        # candidate 1: the request names two short stretches → straight to the frames of every second
        rc, j = cli('video_meta.py', env=env)                # no --cand: the next of the request's order
        v = j['videos'][0]
        assert rc == 0 and v['id'] == 'v01' and j['search_again_after'] is None, j
        assert v['request'] == {'no': '1', 'said': c[0]['note'], 'look_first': ['2:00-2:20', '0:10-0:25'],
                                'leave_out': ['5:00-5:30']}, v['request']
        assert j['next'].startswith('video_fine.py --cand v01 --window 120-140 --window 10-25  ('), j['next']
        rc, j = cli('video_fine.py', '--cand', 'v01', '--window', '120-140', '--window', '10-25', env=env)
        assert rc == 0 and [(x['t0'], x['t1']) for x in j['sections']] == [(117.0, 143.0), (7.0, 28.0)], j
        scores = ['--stage', 'final', '--nf', .9, '--fi', .85, '--eq', .8, '--tf', .9, '--usable-as', 'representative',
                  '--source-kind', 'original', '--ai-imagery', 'no']
        take = ['--cand', 'v01', '--in', 120, '--out', 127, '--obs', 'a silver deck on a shelf, lamp to the left']
        rc, j = cli('shot.py', 'judge', *take, *scores, env=env)
        assert rc == 1 and j['error'] == 'rules_unanswered' and j['missing'] == ['H1', 'H2', 'S1', 'S2', 'S3'], j
        rc, j = cli('shot.py', 'judge', *take, *scores, '--rules', 'H1=y,H2=y,S1=3,S2=1,S3=1', env=env)
        assert rc == 1 and j['error'] == 'bad_rule_answer' and j['bad'] == ['S1=3 (0 to 2)'], j
        rc, j = cli('shot.py', 'judge', *take, *scores, '--rules', 'H1=y,H2=y,H9=y,S1=1,S2=1,S3=1', env=env)
        assert rc == 1 and j['error'] == 'unknown_rule' and j['unknown'] == ['H9'], j
        assert state_of_in(st_dir, sid)['cands']['v01']['state'] == 'fine', 'a refused judgement changes nothing'
        rc, j = cli('shot.py', 'judge', *take, *scores, '--rules', 'H1=y,H2=y,S1=1,S2=1,S3=1', env=env)
        vd = j['verdict']
        assert rc == 0 and vd['accepted'] and vd['rules']['soft_total'] == 3 and vd['rules']['reaches_bar'] is False, j
        rc, j = cli('video_clip.py', '--cand', 'v01', env=env)
        assert rc == 0 and j['stop_lane'] is False and j['media_ready'] == 1, j
        assert j['next'].startswith("This take is accepted with S 3 of 6, under the request's stop") \
            and 'video_meta.py --cand v02' in j['next'], j['next']

        # candidate 2: named in full → the coarse sheet first. A failed H rule rejects, whatever the scores
        rc, j = cli('video_meta.py', '--cand', 'v02', env=env)
        assert rc == 0 and j['videos'][0]['request']['look_first'] == 'the whole video', j
        assert j['next'].startswith('video_coarse.py --cand v02  (the request names the whole video)'), j['next']
        assert cli('video_fine.py', '--cand', 'v02', '--window', '120-140', env=env)[0] == 0
        rc, j = cli('shot.py', 'judge', '--cand', 'v02', '--in', 120, '--out', 127, '--obs', 'a CD player, no cassette deck',
                    *scores, '--rules', 'H1=n,H2=y,S1=2,S2=2,S3=2', env=env)
        vd = j['verdict']
        assert rc == 0 and not vd['accepted'] and vd['reject_reason'] == 'hard:RULE_H1' and vd['rules']['failed'] == ['H1'], j
        assert 'video_meta.py --cand v03' in j['next'], j['next']

        # candidate 6: a stretch longer than a fine window → coarse spans; one that lies after the end is named.
        # Four points reach the bar's number, but S1 ≥ 1 is part of the stop: the shot goes on
        rc, j = cli('video_meta.py', '--cand', 'v03', env=env)
        v = j['videos'][0]
        assert rc == 0 and v['request']['outside_this_video'] == ['12:00-12:20'] and v['request']['no'] == '6', v
        assert j['next'].startswith('video_coarse.py --cand v03 --spans 60-180  ('), j['next']
        assert cli('video_coarse.py', '--cand', 'v03', '--spans', '60-180', env=env)[0] == 0
        assert cli('shot.py', 'judge', '--cand', 'v03', '--stage', 'coarse', '--windows', '100-110', env=env)[0] == 0
        assert cli('video_fine.py', '--cand', 'v03', env=env)[0] == 0
        rc, j = cli('shot.py', 'judge', '--cand', 'v03', '--in', 100, '--out', 106.5, '--obs', 'a deck under daylight',
                    *scores, '--rules', 'H1=y,H2=y,S1=0,S2=2,S3=2', env=env)
        assert rc == 0 and j['verdict']['accepted'] and j['verdict']['rules']['reaches_bar'] is False, j
        rc, j = cli('video_clip.py', '--cand', 'v03', env=env)
        assert rc == 0 and j['stop_lane'] is False and 'video_meta.py --cand v04' in j['next'], j

        # the reserve: lower scores than candidate 6, but it reaches the request's bar → the shot stops on it
        rc, j = cli('video_meta.py', env=env)
        v = j['videos'][0]
        assert rc == 0 and v['id'] == 'v04' and v['request']['reserve'] is True, v
        assert j['next'].startswith('video_fine.py --cand v04 --window 30-45 --window 70-80  ('), j['next']
        assert cli('video_fine.py', '--cand', 'v04', '--window', '30-45', env=env)[0] == 0
        rc, j = cli('shot.py', 'judge', '--cand', 'v04', '--stage', 'final', '--in', 30, '--out', 36, '--nf', .75, '--fi', .8,
                    '--eq', .7, '--tf', .8, '--usable-as', 'representative', '--source-kind', 'original', '--ai-imagery', 'no',
                    '--obs', 'a deck beside a lamp, slow pan', '--rules', 'H1=y,H2=y,S1=2,S2=1,S3=1', env=env)
        assert rc == 0 and j['verdict']['accepted'] and j['verdict']['rules']['reaches_bar'] is True, j
        rc, j = cli('video_clip.py', '--cand', 'v04', env=env)
        assert rc == 0 and j['stop_lane'] is True and j['next'] == 'shot.py finish', j

        fin = cli('shot.py', 'finish', env=env)[1]
        res = fin['result']
        assert res['status'] == 'video' and res['lanes'] == {'video': 'found', 'image': 'not_allowed'}, res
        assert res['media']['cand_id'] == 'v04' and [a['cand_id'] for a in res['alternates']] == ['v03', 'v01'], \
            'the take that reaches the bar, then the accepted ones by their points'
        assert res['media']['score'] < res['alternates'][0]['score'], 'the request orders its takes, not the total'
        assert res['search']['video']['rounds_done'] == 0 and res['search']['video']['queries'] == [], res['search']
        gv = res['given']
        assert (gv['from'], gv['candidates'], gv['stopped'], gv['bar']) == ('giv_request.md', 4, 'bar_reached', '4/6'), gv
        assert gv['chosen'] == {'no': 'R1', 'url': 'https://www.youtube.com/watch?v=RESERVEVID1', 'in': '0:30.0',
                                'out': '0:36.0', 'duration_s': 6.0, 'hard': {'H1': True, 'H2': True},
                                'soft': {'S1': 2, 'S2': 1, 'S3': 1}, 'score': 4, 'score_of': 6, 'reaches_bar': True,
                                'what_is_visible': 'a deck beside a lamp, slow pan'}, gv['chosen']
        rows = gv['reviewed']
        assert [(x['no'], x['verdict']) for x in rows] == [('1', 'pass'), ('2', 'fail'), ('6', 'pass'), ('R1', 'pass')], rows
        assert rows[0]['range_read'] == '1:57-2:23 (a frame each second); 0:07-0:28 (a frame each second)', rows[0]
        assert rows[1]['reason'] == 'hard:RULE_H1' and rows[1]['hard'] == {'H1': False, 'H2': True} \
            and rows[1]['what_is_visible'] == 'a CD player, no cassette deck', rows[1]
        assert rows[2]['range_read'].startswith('1:00-3:00 (coarse sheet); 1:37-1:53 (') and rows[2]['score'] == 4, rows[2]
        assert [x['no'] for x in gv['not_taken']] == ['3', '4', '5'] and 'not_looked_at' not in gv, gv
        assert fin['answer']['given'] == gv and fin['answer']['media'][0]['cand_id'] == 'v04', fin['answer']

        # ---- the request alone opens the shot (no plan, no shot file); none of its candidates serves: not found,
        # and nothing is searched after that
        one = TMP / 'giv_one.md'
        one.write_text('Select ONE clip (about 5 seconds usable) for shot giv_s02.\nNARRATION: "A tape deck."\n'
                       'H1. A cassette deck is in frame.\nCANDIDATES:\n'
                       '1. https://vimeo.com/123456789 — a deck demo — range: 0:10–0:30\n', encoding='utf-8')
        rc, j = cli('shot.py', 'begin', '--given', one, env=env)
        assert rc == 0 and j['shot_id'] == 'giv_s02' and j['brief']['narration'] == 'A tape deck.', j
        assert state_of_in(st_dir, 'giv_s02')['kept'] == [], 'a shot that is only what its request says is not compared'
        assert j['brief']['dur_s'] == 5.0 and j['brief']['request']['judge_with'] == '--rules H1=y|n', j['brief']
        assert 'stop_when' not in j['brief']['request'] and j['clock']['limit_s'] == 300, j
        rc, j = cli('video_meta.py', env=env)
        assert rc == 0 and j['next'].startswith('video_fine.py --cand v01 --window 10-30  ('), j
        assert cli('video_fine.py', '--cand', 'v01', '--window', '10-30', env=env)[0] == 0
        rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--stage', 'coarse', '--reject', 'WRONG_SUBJECT', env=env)
        assert rc == 1 and j['error'] == 'obs_needed', j
        rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--stage', 'coarse', '--reject', 'WRONG_SUBJECT',
                    '--obs', 'a CD player on a desk', '--rules', 'H1=n', env=env)
        assert rc == 0 and j['next'].startswith('Every candidate of the request was looked at: shot.py finish'), j
        assert cli('search.py', '--lane', 'video', env=env)[1]['error'] == 'candidates_were_given'
        fin = cli('shot.py', 'finish', env=env)[1]
        res = fin['result']
        assert (res['status'], res['reason'], res['stopped_by']) == ('not_found', 'exhausted', 'exhausted'), res
        assert res['given']['stopped'] == 'list_done' and 'chosen' not in res['given'], res['given']
        row = res['given']['reviewed'][0]
        assert (row['verdict'], row['reason'], row['hard']) == ('fail', 'judge:WRONG_SUBJECT', {'H1': False}), row
        assert row['range_read'] == '0:07-0:33 (a frame each second)', row
        assert fin['answer']['found'] is False and fin['answer']['given']['stopped'] == 'list_done', fin['answer']

        # a finished shot keeps its result when a request comes for it; --force looks at the request's candidates
        rc, j = cli('shot.py', 'begin', '--given', one, env=env)
        assert rc == 0 and j['cached'] and j['request_not_used'] and '--force' in j['hint'], j
        # nor is it put aside when a shot of a plan comes under its id: there is nothing to compare that one with
        rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='giv_s02')), '--given', one, env=env)
        assert rc == 0 and j['cached'] and 'shot_changed' not in j and not (st_dir / 'shots_earlier').exists(), j
        rc, j = cli('shot.py', 'begin', '--given', one, '--force', env=env)
        assert rc == 0 and j['resumed'] is False and len(j['candidates']) == 1, j
        assert cli('shot.py', 'finish', '--force', env=env)[1]['result']['given']['stopped'] == 'incomplete'
        # a shot that is open and searches by itself is not turned into one of a request without --force
        three = TMP / 'giv_three.md'
        three.write_text('For shot giv_s03.\n1. https://vimeo.com/5550001 — a demo\n', encoding='utf-8')
        assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='giv_s03')), env=env)[0] == 0
        rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='giv_s03')), '--given', three, env=env)
        assert rc == 1 and j['error'] == 'shot_open_without_request', j
        rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id='giv_s03')), '--given', three, '--force', env=env)
        assert rc == 0 and j['candidates'][0]['look_first'] == 'the whole video' and j['media_wanted'] == 1, j
        assert set(j['brief']['request']) == {'candidates', 'search'}, 'no rules, no stop: the request only names videos'
        # a request without rules is judged like any other shot: no --rules, and the skill's own stop
        rc, j = cli('video_meta.py', env=env)
        assert rc == 0 and j['next'].startswith('video_coarse.py --cand v01  (the request names the whole video)'), j
        assert cli('video_fine.py', '--cand', 'v01', '--window', '120-140', env=env)[0] == 0
        rc, j = cli('shot.py', 'judge', '--cand', 'v01', '--in', 120, '--out', 127, '--obs', 'a deck', *scores, env=env)
        assert rc == 0 and j['verdict']['accepted'] and 'rules' not in j['verdict'], j
        rc, j = cli('video_clip.py', '--cand', 'v01', env=env)
        assert rc == 0 and j['stop_lane'] is True, j
        res = cli('shot.py', 'finish', env=env)[1]['result']
        assert res['status'] == 'video' and res['given']['stopped'] == 'enough' and 'bar' not in res['given'], res['given']
    finally:
        srv.shutdown()


def state_of_in(state_dir, sid):
    return C.read_json(pathlib.Path(state_dir) / 'shots' / C.safe_name(sid) / 'state.json')


def test_serpapi_rows_and_scrub():
    """A SerpApi answer becomes rows the video filter reads like an engine's; a key in a URL never survives scrub()."""
    from smflib import serpapi
    data = {'video_results': [
        {'title': 'Cassette deck demo', 'link': 'https://www.youtube.com/watch?v=AAAAAAAAAAA', 'video_id': 'AAAAAAAAAAA',
         'channel': {'name': 'Tape Films'}, 'published_date': '6y ago', 'views': 1200, 'length': '15:33',
         'description': 'A deck plays.', 'thumbnail': {'static': 'https://i.ytimg.com/vi/AAAAAAAAAAA/hq.jpg'}},
        {'title': 'Radio now', 'link': 'https://www.youtube.com/watch?v=LIVELIVE001', 'extensions': ['LIVE']},
        {'title': 'no link'}],
        'shorts_results': [{'title': 'a Short', 'link': 'https://www.youtube.com/shorts/SSSSSSSSSSS'}],
        'playlist_results': [{'title': 'a list', 'link': 'https://www.youtube.com/playlist?list=PL1'}]}
    r = serpapi.rows(data)
    assert len(r) == 1 and r[0]['engine'] == 'serpapi' and r[0]['author'] == 'Tape Films' and r[0]['length'] == '15:33', r
    assert r[0]['content'] == '6y ago · 1200 views · A deck plays.' and r[0]['thumbnail'].endswith('hq.jpg'), r
    kept, count, _dropped = searx.process(r, 'video', 8, {}, None, set(), allowed_hosts=['youtube.com'], shot_dur=5)
    assert kept[0]['key'] == 'yt:AAAAAAAAAAA' and kept[0]['length_s'] == 933.0 and count == {'serpapi': 1}, kept
    assert serpapi.rows({'error': "YouTube hasn't returned any results for this query."}) == []
    assert C.scrub('GET https://serpapi.com/search.json?engine=youtube&api_key=SECRET123&q=x failed') == \
        'GET https://serpapi.com/search.json?engine=youtube&api_key=***&q=x failed'
    assert serpapi.settings({'video': {'youtube_backup': {'queries': 1}}})['params']['sp'] == 'EgIQAQ=='


def test_youtube_backup_through_serpapi():
    """The `youtube` engine gives nothing → the round's queries go to YouTube's search through SerpApi (a fake one
    here). Not when the engine answers, not without a key; an answer is paid for once; a spent account pauses it;
    with SearXNG down the round lives on what the stand-in found."""
    try:
        import yaml
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import hashlib
    import http.server
    import threading
    import urllib.parse
    from smflib import serpapi
    key = 'TESTKEYabcdef0123456789TESTKEYabcdef0123456789'
    mode = {'searx': 'yt_silent', 'serp': 'ok'}
    asked = []                                   # every search the fake SerpApi was sent

    def video(q, n, title, length='10:00'):
        vid = 'S%d' % n + hashlib.md5(q.encode()).hexdigest()[:9]
        return {'title': title, 'link': f'https://www.youtube.com/watch?v={vid}', 'video_id': vid, 'length': length,
                'channel': {'name': 'Archive Films'}, 'published_date': '6y ago', 'views': 100, 'description': 'period footage'}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def answer(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            p = urllib.parse.parse_qs(u.query)
            if u.path == '/search':                                  # SearXNG
                if mode['searx'] == 'down':
                    return self.answer(500, {})
                rows = [{'engine': 'google videos', 'url': 'https://www.youtube.com/watch?v=GOOGLEVID01',
                         'title': 'hi-fi stereo cassette deck tour', 'length': '8:00'}]
                if mode['searx'] == 'yt_ok':
                    rows.append({'engine': 'youtube', 'url': 'https://www.youtube.com/watch?v=YTENGINE001',
                                 'title': 'stereo cassette deck in a den', 'length': '6:00'})
                return self.answer(200, {'results': rows, 'unresponsive_engines':
                                         [['youtube', 'timeout']] if mode['searx'] == 'yt_silent' else []})
            if u.path in ('/search.json', '/account.json'):          # SerpApi
                if p.get('api_key') != [key]:
                    return self.answer(401, {'error': 'Invalid API key. Your API key should be here: https://serpapi.com/manage-api-key'})
                if u.path == '/account.json':
                    return self.answer(200, {'plan_name': 'Free Plan', 'searches_per_month': 250, 'total_searches_left': 241,
                                             'account_rate_limit_per_hour': 250, 'this_hour_searches': 1})
                asked.append(p)
                if mode['serp'] == 'spent':
                    return self.answer(429, {'error': 'Your account has run out of searches.'})
                q = p['search_query'][0]
                return self.answer(200, {'search_metadata': {'status': 'Success'}, 'video_results': [
                    video(q, 1, f'{q} period film'), video(q, 2, f'{q} blink', length='0:03'), {'title': 'no link here'}],
                    'shorts_results': [{'title': 'a Short', 'link': 'https://www.youtube.com/shorts/SSSSSSSSSSS'}]})
            self.send_error(404)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        st_dir = TMP / 'state_backup'
        st_dir.mkdir()
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': base, 'query_gap_s': 0}, 'result': {'min_media': 1},
            'video': {'youtube_backup': {'url': base}}}), encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_backup'))
        keyfile = st_dir / 'serpapi_key.txt'
        keyfile.write_text(key + '\n', encoding='utf-8')

        def search(sid, *hints):
            (st_dir / 'active.json').unlink(missing_ok=True)
            rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['youtube_real'],
                                                                     search_hints=list(hints))), env=env)
            assert rc == 0 and j['lanes'] == ['video'], j
            return cli('search.py', '--lane', 'video', env=env)

        # the engine does not answer: the first two of the three queries go to SerpApi
        rc, j = search('bk_s01', 'den stereo cassette deck 1980', 'walnut hi-fi rack footage', 'never sent to the stand-in')
        b = j.get('youtube_backup')
        assert rc == 0 and b == {'used': True, 'why': 'youtube: timeout', 'searches': 2, 'results': 4, 'kept': 2}, j
        assert j['engines'][-1] == 'serpapi' and j['kept_per_engine'] == {'google videos': 1, 'serpapi': 2}, j
        assert j['dropped'] == {'duplicate': 2, 'too_short': 2}, j['dropped']
        mine = [c for c in j['candidates'] if c['engines'] == ['serpapi']]
        assert len(mine) == 2 and all(c['author'] == 'Archive Films' and c['length_s'] == 600.0 for c in mine), j['candidates']
        # the two go out at the same time, so their order at the service is not fixed
        assert sorted(a['search_query'][0] for a in asked) == ['den stereo cassette deck 1980', 'walnut hi-fi rack footage'], asked
        assert all(a['engine'] == ['youtube'] and a['sp'] == ['EgIQAQ=='] and a['gl'] == ['us'] for a in asked), asked
        state_text = (st_dir / 'shots' / 'bk_s01' / 'state.json').read_text(encoding='utf-8')
        assert key not in json.dumps(j) and key not in state_text, 'the key stays in its file'
        r = cli('shot.py', 'finish', '--force', env=env)[1]['result']
        assert r['search']['video']['youtube_backup'] == [{'round': 1, 'used': True, 'why': 'youtube: timeout',
                                                           'searches': 2, 'kept': 2}], r['search']

        # the same questions for another shot: answered from the cache, nothing is paid twice
        rc, j = search('bk_s02', 'den stereo cassette deck 1980', 'walnut hi-fi rack footage')
        b = j['youtube_backup']
        assert rc == 0 and b['used'] and b['searches'] == 0 and b['cached'] == 2 and b['kept'] == 2 and len(asked) == 2, (j, len(asked))

        # the engine answers: the stand-in is not asked and not mentioned
        mode['searx'] = 'yt_ok'
        rc, j = search('bk_s03', 'kitchen radio 1979 footage', 'fm tuner dial closeup')
        assert rc == 0 and 'youtube_backup' not in j and j['kept_per_engine'] == {'google videos': 1, 'youtube': 1}, j
        assert len(asked) == 2

        # no key on this machine: the round goes on as it always did, and says why nothing stood in
        mode['searx'] = 'yt_silent'
        keyfile.unlink()
        rc, j = search('bk_s04', 'record shop 1982 footage', 'turntable stylus closeup')
        assert rc == 0 and j['youtube_backup'] == {'used': False, 'why': 'youtube: timeout', 'reason': 'no_key'}, j
        assert j['new_candidates'] == 1 and len(asked) == 2

        # the account is spent: noted once, then not asked again until the pause is over
        keyfile.write_text(key, encoding='utf-8')
        mode['serp'] = 'spent'
        rc, j = search('bk_s05', 'boombox street 1984 footage', 'cassette single rack')
        b = j['youtube_backup']
        assert rc == 0 and b == {'used': False, 'why': 'youtube: timeout', 'reason': 'quota',
                                 'detail': 'Your account has run out of searches.', 'paused_min': 360}, j
        # the key is set aside under a short hash of it; with no other key, that pauses the service
        block = C.read_json(st_dir / 'serpapi_block.json')
        assert len(asked) == 4 and [e['why'] for e in block['keys'].values()] == ['quota'] and 'until' not in block, block
        assert key not in (st_dir / 'serpapi_block.json').read_text(encoding='utf-8')
        mode['serp'] = 'ok'
        rc, j = search('bk_s06', 'car stereo 1983 footage', 'graphic equalizer sliders')
        b = j['youtube_backup']
        assert rc == 0 and b['used'] is False and b['reason'] == 'quota' and 0 < b['paused_min'] <= 360 and len(asked) == 4, j

        # SearXNG itself is down: the round lives on what the stand-in found; without it the round fails as before
        (st_dir / 'serpapi_block.json').unlink()
        mode['searx'] = 'down'
        rc, j = search('bk_s07', 'tape duplication plant 1981', 'cassette shells conveyor')
        b = j.get('youtube_backup') or {}
        assert rc == 0 and b.get('used') and b['why'] == 'searxng does not answer' and b['kept'] == 2, j
        assert all(c['engines'] == ['serpapi'] for c in j['candidates']) and j['errors'], j
        keyfile.unlink()
        rc, j = search('bk_s08', 'hi-fi shop window 1980', 'receiver dial glow')
        assert rc == 1 and j['error'] == 'searxng_down', j

        # doctor: the account (free) and one live search; a refused key is named and never printed
        cfg = json.loads(json.dumps(C.config()))
        cfg['video']['youtube_backup']['url'] = base
        cfg['video']['google_backup'] = {'enabled': False}       # the other stand-in has a test of its own
        os.environ['SERPAPI_API_KEY'] = key
        try:
            d = serpapi.doctor(cfg, 'diner footage')
            assert d['ok'] and d['account']['searches_left'] == 241 and d['results'] == 2 and d['with_length'] == 2, d
            assert serpapi.state_word(cfg) == 'ready'
            os.environ['SERPAPI_API_KEY'] = 'WRONGKEYWRONGKEYWRONGKEY'
            d = serpapi.doctor(cfg, 'diner footage')
            assert d['ok'] is False and d['error'] == 'bad_key' and 'WRONGKEY' not in json.dumps(d), d
        finally:
            os.environ.pop('SERPAPI_API_KEY', None)
        assert serpapi.state_word(cfg) == 'no key'
    finally:
        srv.shutdown()


def test_google_backup_through_serpapi():
    """`google videos` gives a shot nothing (Google answers SearXNG with a CAPTCHA) → in round 2 the round's queries go
    to Google's web results on YouTube through SerpApi (a fake one here). Not in round 1, not when Google has
    answered. Only links to a YouTube video are taken."""
    try:
        import yaml
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import hashlib
    import http.server
    import threading
    import urllib.parse
    from smflib import serpapi
    key = 'TESTKEYabcdef0123456789TESTKEYabcdef0123456789'
    mode = {'google': 'captcha'}
    asked = []                                   # every search the fake SerpApi was sent

    def vid(prefix, q):
        return prefix + hashlib.md5(q.encode()).hexdigest()[:11 - len(prefix)]

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def answer(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            p = urllib.parse.parse_qs(u.query)
            if u.path == '/search':                                  # SearXNG
                q = p['q'][0]
                rows = [{'engine': 'youtube', 'url': f"https://www.youtube.com/watch?v={vid('YT', q)}",
                         'title': f'{q} footage', 'length': '8:00'}]
                if mode['google'] == 'ok':
                    rows.append({'engine': 'google videos', 'url': f"https://www.youtube.com/watch?v={vid('GV', q)}",
                                 'title': f'{q} tour', 'length': '7:00'})
                return self.answer(200, {'results': rows, 'unresponsive_engines':
                                         [['google videos', 'Suspended: CAPTCHA']] if mode['google'] == 'captcha' else []})
            if u.path in ('/search.json', '/account.json'):          # SerpApi
                if p.get('api_key') != [key]:
                    return self.answer(401, {'error': 'Invalid API key.'})
                if u.path == '/account.json':
                    return self.answer(200, {'plan_name': 'Free Plan', 'searches_per_month': 250, 'total_searches_left': 229})
                asked.append(p)
                if p['engine'] == ['youtube']:
                    return self.answer(200, {'video_results': [{'title': 'a film', 'length': '10:00',
                                                                'link': 'https://www.youtube.com/watch?v=YOUTUBEVID1'}]})
                q = p['q'][0]
                return self.answer(200, {'search_metadata': {'status': 'Success'}, 'organic_results': [
                    {'title': f'{q[:-len(" site:youtube.com")]} demo', 'link': f"https://www.youtube.com/watch?v={vid('G1', q)}",
                     'source': 'YouTube · Dale’s Vintage Audio', 'duration': '10:00', 'date': '3 years ago',
                     'snippet': 'both wells running', 'thumbnail': 'data:image/jpeg;base64,AAAA'},
                    {'title': 'a channel', 'link': 'https://www.youtube.com/@somechannel', 'source': 'YouTube'},
                    {'title': 'a Short', 'link': 'https://www.youtube.com/shorts/SSSSSSSSSSS', 'source': 'YouTube'},
                    {'title': 'a listing', 'link': 'https://reverb.com/item/1', 'source': 'Reverb'}]})
            self.send_error(404)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        st_dir = TMP / 'state_google_backup'
        st_dir.mkdir()
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': base, 'query_gap_s': 0}, 'result': {'min_media': 1},
            'video': {'rounds': [{'engines': ['youtube', 'google videos']}, {'engines': ['youtube']}],
                      'youtube_backup': {'url': base}, 'google_backup': {'url': base}}}), encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_google_backup'))
        (st_dir / 'serpapi_key.txt').write_text(key + '\n', encoding='utf-8')

        def begin(sid, *hints):
            (st_dir / 'active.json').unlink(missing_ok=True)
            shot = dict(SHOT, shot_id=sid, allowed_sources=['youtube_real'], search_hints=list(hints) or SHOT['search_hints'])
            rc, j = cli('shot.py', 'begin', '--shot', shot_file(shot), env=env)
            assert rc == 0 and j['lanes'] == ['video'], j

        # round 1: Google refuses, and nothing stands in yet: the account's searches are kept for round 2
        begin('gb_s01')
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and 'google_backup' not in j and j['unresponsive_engines'] == {'google videos': 'Suspended: CAPTCHA'}, j
        assert asked == [] and j['kept_per_engine'] == {'youtube': 2}, j
        # round 2, with the judge's own queries: the first two of them go to Google through SerpApi
        rc, j = cli('search.py', '--lane', 'video', '--queries', 'double cassette deck demo', 'cassette door closes',
                    'never sent to the stand-in', env=env)
        b = j.get('google_backup')
        assert rc == 0 and b == {'used': True, 'why': 'google videos: Suspended: CAPTCHA', 'searches': 2, 'results': 2,
                                 'kept': 2}, j
        assert j['engines'][-1] == 'serpapi.google' and j['kept_per_engine'] == {'youtube': 3, 'serpapi.google': 2}, j
        mine = [c for c in j['candidates'] if c['engines'] == ['serpapi.google']]
        assert len(mine) == 2 and all(c['author'] == 'Dale’s Vintage Audio' and c['length_s'] == 600.0 for c in mine), mine
        assert sorted(a['q'][0] for a in asked) == ['cassette door closes site:youtube.com',
                                                    'double cassette deck demo site:youtube.com'], asked
        assert all(a['engine'] == ['google'] and a['gl'] == ['us'] and a['hl'] == ['en'] for a in asked), asked
        state_text = (st_dir / 'shots' / 'gb_s01' / 'state.json').read_text(encoding='utf-8')
        assert key not in json.dumps(j) and key not in state_text, 'the key stays in its file'
        r = cli('shot.py', 'finish', '--force', env=env)[1]['result']
        sv = r['search']['video']
        assert sv['google_backup'] == [{'round': 2, 'used': True, 'why': 'google videos: Suspended: CAPTCHA',
                                        'searches': 2, 'kept': 2}], sv
        assert sv['unresponsive_reasons'] == {'google videos': 'Suspended: CAPTCHA'}, 'the result says why, not only who'

        # Google answered this shot in round 1: nothing stands in for it in round 2
        mode['google'] = 'ok'
        begin('gb_s02', 'kitchen radio 1979 footage', 'fm tuner dial closeup')      # other questions: not from the cache
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and j['kept_per_engine'] == {'youtube': 2, 'google videos': 2}, j
        rc, j = cli('search.py', '--lane', 'video', '--queries', 'record shop 1982 footage', env=env)
        assert rc == 0 and 'google_backup' not in j and len(asked) == 2, j
        cli('shot.py', 'finish', '--force', env=env)

        # only links to a YouTube video are taken, with the channel out of "YouTube · <channel>"
        rows = serpapi.google_rows({'organic_results': [
            {'title': 'a', 'link': 'https://www.youtube.com/watch?v=AAAAAAAAAAA', 'source': 'YouTube · Chas Large', 'duration': '1:19:36'},
            {'title': 'b', 'link': 'https://youtu.be/BBBBBBBBBBB'}, {'title': 'c', 'link': 'https://www.youtube.com/playlist?list=PL1'},
            {'title': 'd', 'link': 'https://www.google.com/goto?url=CAES'}, {'title': 'e'}]})
        assert [(x['title'], x['author'], x['length']) for x in rows] == [('a', 'Chas Large', '1:19:36'), ('b', '', None)], rows
        assert all(x['engine'] == 'serpapi.google' for x in rows)

        # doctor: after the youtube stand-in, one live search of this one
        cfg = json.loads(json.dumps(C.config()))
        cfg['video']['youtube_backup']['url'] = cfg['video']['google_backup']['url'] = base
        os.environ['SERPAPI_API_KEY'] = key
        try:
            d = serpapi.doctor(cfg, 'diner footage')
            assert d['ok'] and d['google'] == {'ok': True, 'results': 1, 'seconds': d['google']['seconds'], 'with_length': 1,
                                               'first': 'diner footage demo', 'rounds': [2]}, d
            assert serpapi.settings(cfg, 'google')['for_engine'] == 'google videos' and serpapi.settings(cfg)['for_engine'] == 'youtube'
        finally:
            os.environ.pop('SERPAPI_API_KEY', None)
    finally:
        srv.shutdown()


def test_image_rows_and_side_by_side_queries():
    """A Google Images answer becomes rows the image filter reads like an engine's, with a cap of its own; a shot of
    several things side by side asks for each of them before it asks twice for the first."""
    import search as S
    from smflib import serpapi
    data = {'images_results': [
        {'position': 1, 'title': 'Dolby deck close-up', 'source': 'Hi-Fi Museum', 'link': 'https://hifi.example.org/deck',
         'original': 'https://hifi.example.org/img/deck.jpg', 'original_width': '1600', 'original_height': 1200,
         'thumbnail': 'https://encrypted-tbn0.gstatic.com/images?q=tbn:AAA'},
        {'position': 2, 'title': 'a listing', 'source': 'eBay', 'link': 'https://www.ebay.com/itm/1',
         'original': 'https://i.ebayimg.com/images/g/x/s-l1200.jpg', 'original_width': 1200, 'original_height': 900},
        {'position': 3, 'title': 'a post', 'link': 'https://www.facebook.com/groups/1/posts/2', 'original_width': 900,
         'original': 'https://lookaside.fbsbx.com/lookaside/crawler/media/?media_id=1', 'original_height': 900},
        {'position': 4, 'title': 'tiny', 'link': 'https://small.example.org/p', 'original': 'https://small.example.org/t.jpg',
         'original_width': 300, 'original_height': 225, 'thumbnail': 'data:image/jpeg;base64,AAAA'},
        {'position': 5, 'title': 'no size', 'link': 'https://nosize.example.org/p', 'original': 'https://nosize.example.org/n.jpg'},
        {'position': 6, 'title': 'no picture address', 'link': 'https://x.example.org/p'}]}
    r = serpapi.image_rows(data)
    assert [x['title'] for x in r] == ['Dolby deck close-up', 'a listing', 'a post', 'tiny', 'no size'], r
    assert r[0] == {'engine': 'serpapi.images', 'engines': ['serpapi.images'], 'url': 'https://hifi.example.org/deck',
                    'img_src': 'https://hifi.example.org/img/deck.jpg', 'resolution': '1600 x 1200',
                    'thumbnail_src': 'https://encrypted-tbn0.gstatic.com/images?q=tbn:AAA',
                    'title': 'Dolby deck close-up', 'source': 'Hi-Fi Museum', 'content': ''}, r[0]
    assert r[3]['thumbnail_src'] is None and r[4]['resolution'] is None and serpapi.image_rows({'error': 'x'}) == []
    bl = C.config()['blocklist']
    # a marketplace's listing and a social network's crawler link stand on hosts of the blocklist
    assert [serpapi.usable(x, bl['domains']) for x in r] == [True, False, False, True, True]
    kept, count, dropped = searx.process(r, 'image', 1, bl, None, set(), limits={'min_short': 400}, caps={'serpapi.images': 5})
    assert [c['title'] for c in kept] == ['Dolby deck close-up', 'no size'] and count == {'serpapi.images': 2}, kept
    assert dropped == {'blocklist_domain': 2, 'declared_too_small': 1}, dropped
    assert kept[0]['declared_w'] == 1600 and kept[0]['author'] == 'Hi-Fi Museum', kept[0]
    assert kept[0]['page_url'] == 'https://hifi.example.org/deck' and kept[0]['thumbnail_src'].startswith('https://encrypted-tbn0')
    # without a cap of its own the engine is held to the lane's
    kept, _count, dropped = searx.process(r, 'image', 1, bl, None, set(), limits={'min_short': 400})
    assert len(kept) == 1 and dropped.get('engine_cap') == 1, dropped
    # which engine groups of the image lane it is asked in
    assert serpapi.images_wanted({}, 'web') and not serpapi.images_wanted({}, 'archive')
    assert serpapi.images_wanted({'image': {'google_images': {'groups': ['web', 'backup']}}}, 'backup')
    assert not serpapi.images_wanted({'image': {'google_images': {'enabled': False}}}, 'web')

    # a shot of two things: its own hints ask twice for the first one; each thing's first hint goes first
    two = dict(SHOT, subject={'entity': 'Radio dial and shellac record'},
               search_hints=['tube radio dial close-up 1950s', 'tube radio tuning knob vintage', 'shellac record sleeve 1950s'],
               compare={'axis': 'list', 'items': [
                   {'subject': 'tuning dial of a tube radio', 'search_hints': ['tube radio dial glass 1950s',
                                                                               'tuning knob of a vintage tube set']},
                   {'subject': 'shellac record in its sleeve', 'search_hints': ['shellac record paper sleeve 1950s video',
                                                                                '78 rpm record sleeve vintage']}]})
    assert S.build_queries(two, 'image', 3) == ['tube radio dial glass 1950s', 'shellac record paper sleeve 1950s',
                                               'tuning knob of a vintage tube set'], S.build_queries(two, 'image', 3)
    assert S.item_queries(two)[3] == '78 rpm record sleeve vintage'
    # an item without hints of its own is asked by its subject; four items take turns
    four = dict(two, compare={'items': [{'subject': 'Mayor Ana Lind press portrait, 1980s', 'search_hints': ['Ana Lind 1980s portrait']},
                                        {'subject': 'Judge Omar Reyes press portrait'}, {'subject': ''},
                                        {'subject': 'Dr. Ines Koh', 'search_hints': ['Ines Koh physician 1985', 'Ines Koh portrait']}]})
    assert S.item_queries(four) == ['Ana Lind 1980s portrait', 'Judge Omar Reyes press portrait', 'Ines Koh physician 1985',
                                    'Ines Koh portrait'], S.item_queries(four)
    # the video lane, and a shot of one thing, ask as they did
    assert S.build_queries(two, 'video', 3) == two['search_hints']
    one = dict(two, compare={'items': two['compare']['items'][:1]})
    assert S.item_queries(one) == [] and S.item_queries(SHOT) == []
    assert S.build_queries(one, 'image', 3) == two['search_hints'][:2] + ['Radio dial and shellac record']

def test_google_images_and_keys_in_turn():
    """The image lane's `web` round also asks Google Images through SerpApi (a fake one here), with the first key
    that is not set aside. A key that is out of searches, over its hour or refused is set aside and the next one
    answers the same request, for the video stand-ins as well. No key ever leaves its file."""
    try:
        import yaml
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import hashlib
    import http.server
    import threading
    import urllib.parse
    from smflib import serpapi
    keys = ['KEYONE' + 'a1' * 20, 'KEYTWO' + 'b2' * 20, 'KEYTHREE' + 'c3' * 20]
    how = {k: 'ok' for k in keys}                # ok | spent | hour | bad
    left = dict(zip(keys, (0, 120, 250)))        # what each account says it has left
    asked = []                                   # (place of the key, engine, query) of every search the fake SerpApi got
    slow = set()                                 # queries whose answer takes longer than a round waits, the first time

    def tag(q):
        return hashlib.md5(q.encode()).hexdigest()[:6]

    def picture(q, n, host, w=1600, h=1200):
        return {'position': n, 'title': f'{q} picture {n}', 'source': host, 'link': f'https://{host}/page/{tag(q)}{n}',
                'original': f'https://{host}/img/{tag(q)}{n}.jpg', 'original_width': w, 'original_height': h,
                'thumbnail': f'https://encrypted-tbn0.gstatic.com/images?q=tbn:{tag(q)}{n}'}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def answer(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            try:
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:                      # the one who asked has stopped waiting
                pass

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            p = urllib.parse.parse_qs(u.query)
            if u.path == '/search':                                  # SearXNG: one result a query
                q = p['q'][0]
                if 'youtube' in p.get('engines', [''])[0].split(','):
                    return self.answer(200, {'results': [{'engine': 'google videos', 'title': f'{q} tour', 'length': '8:00',
                                                          'url': f'https://www.youtube.com/watch?v=G{tag(q)}0000'}],
                                             'unresponsive_engines': [['youtube', 'timeout']]})
                return self.answer(200, {'results': [{'engine': 'bing images', 'url': f'https://museum.example.org/{tag(q)}',
                                                      'img_src': f'https://museum.example.org/{tag(q)}.jpg',
                                                      'title': f'{q} at the museum', 'resolution': '1200 x 900'}],
                                         'unresponsive_engines': []})
            if u.path in ('/search.json', '/account.json'):          # SerpApi
                k = (p.get('api_key') or [''])[0]
                if u.path == '/search.json' and k in keys:
                    asked.append((keys.index(k) + 1, p['engine'][0], (p.get('q') or p.get('search_query'))[0]))
                if k not in keys or how[k] == 'bad':
                    return self.answer(401, {'error': 'Invalid API key. Your API key should be here: https://serpapi.com/manage-api-key'})
                if u.path == '/account.json':
                    return self.answer(200, {'plan_name': 'Free Plan', 'searches_per_month': 250, 'total_searches_left': left[k],
                                             'account_rate_limit_per_hour': 50, 'this_hour_searches': 50 if how[k] == 'hour' else 3})
                if how[k] == 'spent':
                    return self.answer(429, {'error': 'Your account has run out of searches.'})
                if how[k] == 'hour':     # the service's own words are not known here; the script looks for "hour" or "throughput"
                    return self.answer(429, {'error': 'You are over the hourly throughput limit of your plan.'})
                if p['engine'] == ['youtube']:
                    q = p['search_query'][0]
                    return self.answer(200, {'video_results': [{'title': f'{q} period film', 'length': '10:00', 'video_id': 'x',
                                                                'link': f'https://www.youtube.com/watch?v=S{tag(q)}0000'}]})
                q = p['q'][0]
                if q in slow:            # still being worked on; asked again later, the service has the answer
                    slow.discard(q)
                    time.sleep(6)
                return self.answer(200, {'search_metadata': {'status': 'Success'}, 'images_results': [
                    picture(q, 1, 'hifi.example.org'), picture(q, 2, 'www.ebay.com'),
                    dict(picture(q, 3, 'www.facebook.com'), original=f'https://lookaside.fbsbx.com/lookaside/crawler/media/?media_id={tag(q)}'),
                    picture(q, 4, 'small.example.org', 320, 240), picture(q, 5, 'decks.example.org'),
                    picture(q, 6, 'tapes.example.org'), picture(q, 7, 'more.example.org')]})
            self.send_error(404)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        st_dir = TMP / 'state_gimages'
        st_dir.mkdir()
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': base, 'query_gap_s': 0}, 'result': {'min_media': 1},
            # the archive round asks no service of its own here (archive.org is never reached from a test)
            'image': {'google_images': {'url': base, 'keep': 3, 'timeout_s': 4},
                      'groups': {'archive': {'engines': ['flickr'], 'api': []}}},
            'video': {'youtube_backup': {'url': base}, 'google_backup': {'url': base}}}), encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_gimages'))
        keyfile, blockfile = st_dir / 'serpapi_key.txt', st_dir / 'serpapi_block.json'
        # one key a line; a comment, an empty line and a key written twice change nothing
        keyfile.write_text(f'# the keys of this machine\n{keys[0]}  # first\n\n{keys[1]}\n{keys[0]}\n{keys[2]}\n', encoding='utf-8')

        def search(sid, *hints, sources=('product_photo',), **more):
            (st_dir / 'active.json').unlink(missing_ok=True)
            rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=list(sources),
                                                                     search_hints=list(hints), **more)), env=env)
            lane = 'video' if 'youtube_real' in sources else 'image'
            assert rc == 0 and j['lanes'] == [lane], j
            return cli('search.py', '--lane', lane, env=env)

        def hidden(*texts):
            return not any(k in t for k in keys for t in texts)

        # every key is fine: the round's first two queries go to Google Images with the first key. Of the seven
        # pictures of an answer two stand on blocked hosts, one is too small, and three of the other four are taken
        rc, j = search('gi_s01', 'dolby deck faceplate 1973', 'chrome cassette 1974', 'this one stays with searxng')
        g = j.get('google_images')
        assert rc == 0 and g == {'used': True, 'searches': 2, 'results': 14, 'key': '1/3', 'kept': 6,
                                 'left_out': {'blocklist': 4, 'small': 2, 'beyond_keep': 2}}, j
        assert j['group'] == 'web' and j['engines'][-1] == 'serpapi.images' and j['next'] == 'image_thumbs.py', j
        assert j['kept_per_engine'] == {'bing images': 3, 'serpapi.images': 6} and j['dropped'] == {}, j
        assert sorted(asked) == [(1, 'google_images', 'chrome cassette 1974'), (1, 'google_images', 'dolby deck faceplate 1973')], asked
        state_text = (st_dir / 'shots' / 'gi_s01' / 'state.json').read_text(encoding='utf-8')
        assert hidden(json.dumps(j), state_text), 'a key stays in its file'
        mine = [c for c in json.loads(state_text)['cands'].values() if c.get('engine') == 'serpapi.images']
        assert len(mine) == 6 and all(c['declared_w'] == 1600 and c['thumbnail_src'].startswith('https://encrypted-tbn0')
                                      and c['img_src'].endswith('.jpg') and '/page/' in c['page_url'] for c in mine), mine
        assert sorted({c['author'] for c in mine}) == ['decks.example.org', 'hifi.example.org', 'tapes.example.org'], mine
        r = cli('shot.py', 'finish', '--force', env=env)[1]['result']
        assert r['search']['image']['google_images'] == [{'round': 1, 'used': True, 'searches': 2, 'kept': 6, 'key': '1/3'}], r['search']

        # the same questions for another shot: answered from the cache, nothing is paid twice
        rc, j = search('gi_s02', 'dolby deck faceplate 1973', 'chrome cassette 1974')
        g = j['google_images']
        assert rc == 0 and g['used'] and g['searches'] == 0 and g['cached'] == 2 and g['kept'] == 6 and 'key' not in g, j
        assert len(asked) == 2

        # the first key's account is out of searches: it is set aside, and the second key answers the same requests
        how[keys[0]] = 'spent'
        rc, j = search('gi_s03', 'cassette deck vu meters 1975', 'tape head closeup 1976')
        g = j['google_images']
        assert rc == 0 and g['used'] and g['searches'] == 2 and g['key'] == '2/3' and g['kept'] == 6 and 'reason' not in g, j
        assert sorted(a[0] for a in asked[2:]) == [1, 1, 2, 2], asked
        block = C.read_json(blockfile)
        assert [e['why'] for e in block['keys'].values()] == ['quota'] and 'until' not in block, block
        assert all(len(m) == 10 for m in block['keys']) and hidden(blockfile.read_text(encoding='utf-8'), json.dumps(j))
        # while it is set aside it is not asked at all
        rc, j = search('gi_s04', 'record shop counter 1978', 'hi-fi showroom 1979')
        assert rc == 0 and j['google_images']['key'] == '2/3' and [a[0] for a in asked[6:]] == [2, 2], (j, asked)

        # the second key is over its hour: set aside for an hour, the third one answers
        how[keys[1]] = 'hour'
        rc, j = search('gi_s05', 'reel to reel recorder 1972', 'turntable tonearm 1974')
        assert rc == 0 and j['google_images']['key'] == '3/3' and sorted(a[0] for a in asked[8:]) == [2, 2, 3, 3], (j, asked)
        waits = sorted(round((e['until'] - time.time()) / 60) for e in C.read_json(blockfile)['keys'].values())
        assert waits[0] in (59, 60) and waits[1] in (359, 360), waits

        # the third key is refused: no key is left. The round goes on with what SearXNG gave and says why
        how[keys[2]] = 'bad'
        rc, j = search('gi_s06', 'boombox on a stoop 1984', 'walkman belt clip 1982')
        g = j['google_images']
        assert rc == 0 and g['used'] is False and g['reason'] == 'bad_key' and g['paused_min'] in (59, 60) and 'key' not in g, j
        assert j['new_candidates'] == 3 and 'serpapi.images' not in j['engines'] and hidden(json.dumps(j)), j
        assert sorted(a[0] for a in asked[12:]) == [3, 3], asked
        # until the first of them is due again nothing is sent
        rc, j = search('gi_s07', 'car stereo dashboard 1983', 'graphic equalizer 1981')
        g = j['google_images']
        assert rc == 0 and g['used'] is False and g['reason'] == 'quota' and g['paused_min'] in (59, 60), j
        assert set(g) == {'used', 'reason', 'paused_min'} and len(asked) == 14, (j, len(asked))

        # the video stand-in takes the keys in the same turn: the first is still spent, the second answers
        blockfile.unlink()
        how.update({keys[1]: 'ok', keys[2]: 'ok'})
        rc, j = search('gi_s08', 'den stereo system 1980', 'walnut hi-fi rack 1979', sources=('youtube_real',))
        b = j.get('youtube_backup')
        assert rc == 0 and b == {'used': True, 'why': 'youtube: timeout', 'searches': 2, 'results': 2, 'kept': 2, 'key': '2/3'}, j
        assert sorted((a[0], a[1]) for a in asked[14:]) == [(1, 'youtube'), (1, 'youtube'), (2, 'youtube'), (2, 'youtube')], asked
        assert 'google_images' not in j

        # a shot of two things side by side, opened from its file: the first hint of each thing is asked first, so
        # the two queries that go to Google Images ask for both things
        rc, j = search('gi_s10', 'dolby badge closeup 1973', 'dolby switch on a deck 1974', compare={'items': [
            {'subject': 'Dolby badge', 'search_hints': ['dolby logo on a faceplate 1973', 'dolby nr switch 1974']},
            {'subject': 'chrome cassette', 'search_hints': ['chromium dioxide cassette 1972', 'crolyn tape box 1971']}]})
        assert rc == 0 and j['queries'] == ['dolby logo on a faceplate 1973', 'chromium dioxide cassette 1972', 'dolby nr switch 1974'], j
        assert sorted(asked[18:]) == [(2, 'google_images', 'chromium dioxide cassette 1972'),
                                      (2, 'google_images', 'dolby logo on a faceplate 1973')], asked[18:]

        # An answer that does not come in time is not lost. The query is named in `late` and the service is not
        # paused; the shot's next image round, of whichever engine group, asks it again by itself, and the service
        # has the answer by then. After that nothing is owed.
        slow.add('walkman on a park bench 1983')
        rc, j = search('gi_s11', 'walkman on a park bench 1983', 'headphones foam pads 1982')
        g = j['google_images']
        assert rc == 0 and g['used'] and g['late'] == ['walkman on a park bench 1983'] and g['searches'] == 2, j
        assert g['kept'] == 3 and 'reason' not in g and 'until' not in (C.read_json(blockfile) or {}), (j, C.read_json(blockfile))
        n = len(asked)
        rc, j = cli('search.py', '--lane', 'image', env=env)
        g = j.get('google_images') or {}
        assert rc == 0 and j['group'] == 'archive' and g.get('used') and g['picked_up'] == 1 and g['kept'] == 3, j
        assert 'late' not in g and [a[1:] for a in asked[n:]] == [('google_images', 'walkman on a park bench 1983')], (j, asked[n:])
        rc, j = cli('search.py', '--lane', 'image', env=env)
        assert rc == 0 and j['group'] == 'backup' and 'google_images' not in j and len(asked) == n + 1, j
        r = cli('shot.py', 'finish', '--force', env=env)[1]['result']
        assert [(x['round'], x.get('late'), x.get('picked_up')) for x in r['search']['image']['google_images']] ==             [(1, ['walkman on a park bench 1983'], None), (2, None, 1)], r['search']

        # no key on this machine: the round goes on as it always did, and says so
        keyfile.unlink()
        rc, j = search('gi_s09', 'cassette single rack 1988', 'tape duplication plant 1981')
        assert rc == 0 and j['google_images'] == {'used': False, 'reason': 'no_key'} and j['new_candidates'] == 3, j

        # doctor, in this process: every key's account by its place, a key that was set aside although its account
        # can search is taken back, and one live search of Google Images
        cfg = json.loads(json.dumps(C.config()))
        cfg['video']['youtube_backup']['url'] = cfg['video']['google_backup']['url'] = base
        cfg['image']['google_images'] = dict(cfg['image'].get('google_images') or {}, url=base)
        os.environ['SERPAPI_API_KEY'] = ', '.join(keys)
        try:
            assert serpapi.keys() == keys and serpapi.state_word(cfg) == 'ready (3 of 3 keys)'
            serpapi.set_aside(keys[1], 'quota', 'left over from yesterday', 600)
            assert serpapi.state_word(cfg, 'images') == 'ready (2 of 3 keys)' and serpapi.key() == keys[0]
            d = serpapi.doctor(cfg, 'diner footage', 'diner 1965')
            assert d['ok'] and d['keys'] == 3 and [a['key'] for a in d['accounts']] == [1, 2, 3], d
            assert [a['searches_left'] for a in d['accounts']] == [0, 120, 250] and not any('set_aside' in a for a in d['accounts']), d
            assert d['images'] == {'ok': True, 'query': 'diner 1965', 'results': 7, 'seconds': d['images']['seconds'], 'usable': 5,
                                   'with_size': 7, 'first': 'diner 1965 picture 1', 'groups': ['web']}, d
            # the live search found the first key spent: it is set aside now, the second one is back in use
            assert serpapi.aside(keys[0])[0] == 'quota' and serpapi.aside(keys[1]) is None and serpapi.key() == keys[1]
            assert serpapi.state_word(cfg) == 'ready (2 of 3 keys)'
            assert hidden(json.dumps(d), serpapi.block_file().read_text(encoding='utf-8'))
            cfg['image']['google_images']['enabled'] = False
            assert serpapi.state_word(cfg, 'images') == 'off' and 'images' not in serpapi.doctor(cfg, 'diner footage', 'diner 1965')
            # every key refused: said once, by the first key's answer
            how.update({k: 'bad' for k in keys})
            d = serpapi.doctor(cfg, 'diner footage', 'diner 1965')
            assert d['ok'] is False and d['error'] == 'bad_key' and [a.get('error') for a in d['accounts']] == ['bad_key'] * 3, d
            assert hidden(json.dumps(d))
        finally:
            os.environ.pop('SERPAPI_API_KEY', None)
            serpapi.block_file().unlink(missing_ok=True)
        assert serpapi.keys() == [] and serpapi.state_word(cfg) == 'no key'
    finally:
        srv.shutdown()


def _pexels_clip(vid, slug, w, h, dur, heights, files_base='https://videos.pexels.com/video-files', user='Ana Film'):
    """One video of a Pexels answer: its mp4 renditions by height, and an HLS entry that is no file."""
    return {'id': vid, 'width': w, 'height': h, 'duration': dur,
            'url': f'https://www.pexels.com/video/{slug}-{vid}/' if slug else f'https://www.pexels.com/video/{vid}/',
            'image': f'https://images.pexels.com/videos/{vid}/pic.jpeg', 'tags': [],
            'user': {'id': 7, 'name': user, 'url': 'https://www.pexels.com/@someone'},
            'video_files': [{'id': vid * 10 + n, 'quality': 'hd' if x >= 720 else 'sd', 'file_type': 'video/mp4',
                             'width': int(x * w / h), 'height': x, 'fps': 30.0, 'size': x * 10_000,
                             'link': f'{files_base}/{vid}-{x}.mp4'} for n, x in enumerate(heights)]
            + [{'id': vid * 10 + 9, 'quality': 'hls', 'file_type': 'application/x-mpegURL', 'width': None, 'height': None,
                'link': f'{files_base}/{vid}.m3u8'}]}


def test_pexels_rows_keys_and_renditions():
    """A Pexels answer becomes candidates that carry their files; the keys of a machine; which rendition is fetched."""
    from smflib import pexels, stock
    from smflib import ytdlp as Y
    data = {'videos': [_pexels_clip(11, 'car-on-road', 1920, 1080, 16, [1080, 720, 360, 240]),
                       _pexels_clip(12, 'upright-clip', 1080, 1920, 12, [1920, 960]),
                       _pexels_clip(13, 'a-long-film', 1920, 1080, 600, [1080, 360]),       # over max_duration_s
                       _pexels_clip(14, 'small-clip', 960, 540, 10, [540, 360]),            # best file below min_height
                       _pexels_clip(15, '', 3840, 2160, 9, [2160, 1440, 1080, 360])]}       # a page address without words
    r = pexels.rows(data)
    assert [x['title'] for x in r] == ['Car on road', 'Pexels video 15'], [x['title'] for x in r]
    a, info = r[0], r[0]['_info']
    assert a['engine'] == 'pexels' and a['author'] == 'Ana Film' and a['length'] == 16.0 and a['content'].startswith('1920x1080')
    assert [f['height'] for f in info['direct_files']] == [1080, 720, 360, 240], 'the HLS entry is no file'
    assert Y.max_height(info) == 1080 and Y.sub_tracks(info) == [] and info['uploader'] == 'Ana Film'
    kept, count, _dropped = searx.process(r, 'video', 8, {}, None, set(), allowed_hosts=['youtube.com', pexels.HOST], shot_dur=5)
    assert kept[0]['key'] == 'url:pexels.com/video/car-on-road-11' and kept[0]['host'] == 'pexels.com', kept[0]
    assert kept[0]['length_s'] == 16.0 and count == {'pexels': 2}
    assert searx.process(r, 'video', 8, {}, None, set(), allowed_hosts=['youtube.com'])[2] == {'host_not_allowed': 2}

    # the rendition that is fetched: the largest not above the height asked for, else the smallest
    files = info['direct_files']
    assert [stock.pick(files, h)['height'] for h in (100, 240, 480, 1080, 2160)] == [240, 240, 360, 1080, 1080]
    assert stock.pick(files, 1080, limit=8_000_000)['height'] == 720, 'a file over the limit is passed over'
    stock.remember(kept[0]['key'], info)                 # where ytdlp.info() and the downloads look
    assert [f['height'] for f in stock.files(kept[0]['key'])] == [240, 360, 720, 1080] and stock.files('yt:NOSUCHVIDEO') == []
    assert C.read_json(Y.info_path(kept[0]['key']))['duration'] == 16.0

    # the keys of a machine: one a line, comments and repeats left out
    keep = os.environ.get('PEXELS_API_KEY')
    try:
        os.environ['PEXELS_API_KEY'] = '# my keys\n' + 'A' * 56 + '\n\n  ' + 'B' * 56 + '  \n' + 'A' * 56 + '\nshort\n'
        assert pexels.keys() == ['A' * 56, 'B' * 56]
        os.environ.pop('PEXELS_API_KEY')
        assert pexels.keys() == [] and pexels.state_word(C.config()) == 'no key'
        (C.state_dir() / 'pexels_key.txt').write_text('C' * 56 + '\n' + 'D' * 56 + '\n', encoding='utf-8')
        assert pexels.keys() == ['C' * 56, 'D' * 56] and pexels.state_word(C.config()) == 'ready (2 keys)'
    finally:
        (C.state_dir() / 'pexels_key.txt').unlink(missing_ok=True)
        if keep is not None:
            os.environ['PEXELS_API_KEY'] = keep

    # asked only for a shot whose plan allows stock footage, in the rounds named
    stock_shot, other = {'allowed_sources': ['youtube_real', 'stock_video']}, {'allowed_sources': ['youtube_real']}
    cfg = C.config()
    assert pexels.wanted(stock_shot, cfg, 1) and pexels.wanted(stock_shot, cfg, 2) and not pexels.wanted(other, cfg, 1)
    only2 = {'video': {'stock': {'pexels': {'rounds': [2]}}}}
    assert not pexels.wanted(stock_shot, only2, 1) and pexels.wanted(stock_shot, only2, 2)
    assert not pexels.wanted(stock_shot, {'video': {'stock': {'pexels': {'enabled': False}}}}, 1)


def test_stock_footage_from_pexels():
    """A shot whose plan allows `stock_video` gets Pexels' clips as candidates; they are read, cut and returned from
    their files with no call to yt-dlp. A shot without `stock_video` does not ask Pexels; a refused key is passed
    over, a rate limit is not. A server here stands in for SearXNG, for Pexels' search and for its file host.
    (A real shot wanting a car driving away at dusk read 13 YouTube videos and found nothing.)"""
    try:
        import yaml
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import http.server
    import threading
    import urllib.parse
    close_active()
    good, bad, limited = 'G' * 56, 'B' * 56, 'L' * 56
    seen = {'api': [], 'files': [], 'dropped': []}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            base = f'http://127.0.0.1:{self.server.server_address[1]}'
            code, ctype = 200, 'application/json'
            if u.path == '/search':                                  # SearXNG
                body = json.dumps({'results': [
                    {'engine': 'youtube', 'url': 'https://www.youtube.com/watch?v=ROADMOVIE01', 'author': 'A Vlogger',
                     'title': 'road trip vlog part 7', 'length': '12:00'},
                    {'engine': 'bing videos', 'url': 'https://www.pexels.com/video/a-page-bing-found-777/',
                     'title': 'car on a road at dusk - Pexels', 'length': '0:20'}], 'unresponsive_engines': []}).encode()
            elif u.path == '/videos/search':                         # Pexels' search
                key = self.headers.get('Authorization') or ''
                seen['api'].append((key, urllib.parse.parse_qs(u.query)))
                # a request that gets no answer: every one of a query with "dead" in it, the first one of a query
                # with "slow" in it
                asked = urllib.parse.parse_qs(u.query).get('query', [''])[0]
                if 'dead' in asked or ('slow' in asked and asked not in seen['dropped']):
                    seen['dropped'].append(asked)
                    self.close_connection = True
                    return
                if key == limited:
                    code, body = 429, json.dumps({'error': 'Rate limit exceeded'}).encode()
                elif key != good:
                    code, body = 401, json.dumps({'error': 'Unauthorized'}).encode()
                else:
                    body = json.dumps({'page': 1, 'per_page': 24, 'total_results': 3, 'videos': [
                        _pexels_clip(101, 'vintage-car-driving-away-on-a-road-at-sunset', 3840, 2160, 9, [2160, 1080, 360, 240],
                                     base + '/files', 'Nuh K'),
                        _pexels_clip(102, 'car-interior-at-night', 1920, 1080, 30, [1080, 240], base + '/files'),
                        _pexels_clip(103, 'an-upright-road-clip', 1080, 1920, 12, [1920, 960], base + '/files')]}).encode()
            elif u.path.startswith('/files/'):                       # Pexels' file host
                seen['files'].append(u.path.rsplit('/', 1)[-1])
                body, ctype = b'\0' * 30000, 'video/mp4'
            else:
                self.send_error(404)
                return
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        st_dir, fakes, log = TMP / 'state_stock', ROOT / 'tests' / 'fakes', TMP / 'fake_calls_stock.log'
        st_dir.mkdir()
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': base}, 'ytdlp': {'pace_s': 0}, 'result': {'min_media': 1},
            'video': {'stock': {'pexels': {'url': base}}, 'youtube_backup': {'enabled': False},
                      'google_backup': {'enabled': False}},
            'tools': {'ytdlp': [sys.executable, str(fakes / 'fake_ytdlp.py')],
                      'ffmpeg': [sys.executable, str(fakes / 'fake_ff.py'), 'ffmpeg'],
                      'ffprobe': [sys.executable, str(fakes / 'fake_ff.py'), 'ffprobe']}}), encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_stock'), SMF_FAKE_BASE=base,
                   SMF_FAKE_LOG=str(log), SMF_FAKE_DUR='9.0', PEXELS_API_KEY=f'{bad}\n{good}\n')
        road = dict(SHOT, subject={'entity': 'Car on an open road', 'entity_type': 'object', 'exact_required': False},
                    shot_idea='A car drives away down a quiet road into warm dusk light.', hard_constraints=[],
                    identity={}, narration='He was paying for it, and then taking it with him.')
        sid = 'stock_s01'
        shot = dict(road, shot_id=sid, allowed_sources=['stock_video', 'youtube_real'],
                    search_hints=['car driving away road sunset', 'vintage car road dusk'])
        assert cli('shot.py', 'begin', '--shot', shot_file(shot), env=env)[1]['lanes'] == ['video']

        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and j['stock'] == {'source': 'pexels', 'used': True, 'searches': 2, 'results': 4, 'kept': 2}, j
        assert j['engines'][-1] == 'pexels' and j['new_candidates'] == 3 and j['kept_per_engine']['pexels'] == 2, j
        # the Pexels page another engine linked to has no files: it is not offered; the upright clip never came
        assert j['dropped'] == {'duplicate': 4, 'stock_page_without_files': 1}, j['dropped']
        first = j['candidates'][0]
        assert first['host'] == 'pexels.com' and first['engines'] == ['pexels'] and first['length_s'] == 9.0, first
        assert first['title'] == 'Vintage car driving away on a road at sunset' and first['author'] == 'Nuh K', first
        px = first['id']
        # the refused key was passed over; the search asked for landscape clips of Full HD and more
        assert sorted(k for k, _q in seen['api']) == [bad, bad, good, good], [k[:1] for k, _q in seen['api']]
        asked = [q for k, q in seen['api'] if k == good]
        assert sorted(q['query'][0] for q in asked) == ['car driving away road sunset', 'vintage car road dusk'], asked
        assert all(q['orientation'] == ['landscape'] and q['size'] == ['medium'] and q['per_page'] == ['24'] for q in asked)
        # no key in an answer, in the shot's state or in the cache
        assert good not in json.dumps(j) and bad not in json.dumps(j)
        for p in list(st_dir.rglob('*.json')):
            text = p.read_text(encoding='utf-8', errors='replace')
            assert good not in text and bad not in text, p

        rc, j = cli('video_meta.py', '--cand', px, env=env)
        v = j['videos'][0]
        assert rc == 0 and v['rejected'] is None and (v['duration_s'], v['max_height'], v['uploader']) == (9.0, 2160, 'Nuh K'), j
        assert v['coarse'] == {'mode': 'download'} and v['subtitles'] == 'none', v

        rc, j = cli('video_coarse.py', '--cand', px, env=env)
        assert rc == 0 and j['mode'] == 'download_frames' and j['step_s'] == 1.0 and len(j['sheets']) == 1, j
        rc, j = cli('shot.py', 'judge', '--cand', px, '--stage', 'coarse', '--windows', '2-9', env=env)
        assert rc == 0, j
        rc, j = cli('video_fine.py', '--cand', px, env=env)
        sec = j['sections'][0]
        assert rc == 0 and (sec['t0'], sec['t1'], sec['cuts']) == (0.0, 9.0, []) and sec['takes'] == [[0.0, 9.0, 9.0]], j
        final = ['--stage', 'final', '--nf', .9, '--fi', .85, '--eq', .8, '--tf', .9, '--usable-as', 'representative',
                 '--source-kind', 'original', '--ai-imagery', 'no', '--obs', 'a red car recedes down an empty road at sunset']
        rc, j = cli('shot.py', 'judge', '--cand', px, '--in', 3, '--out', 9, *final, env=env)
        assert rc == 0 and j['verdict']['accepted'] and j['verdict']['usable_s'] == 6.0, j
        rc, j = cli('video_clip.py', '--cand', px, env=env)
        assert rc == 0 and j['height'] == 1080 and j['stop_lane'] is True and j['fallback'] is None, j
        # one small file to lay the clip out, one for the fine frames, and the 1080p file (not the 4K one) for the clip
        assert seen['files'] == ['101-240.mp4', '101-360.mp4', '101-1080.mp4'], seen['files']
        assert not log.exists(), 'no step of a stock clip calls yt-dlp'

        r = cli('shot.py', 'finish', env=env)[1]['result']
        m = r['media']
        assert r['status'] == 'video' and m['engine'] == 'pexels' and m['host'] == 'pexels.com' and m['uploader'] == 'Nuh K', r
        assert m['key'] == 'url:pexels.com/video/vintage-car-driving-away-on-a-road-at-sunset-101@3.0-9.0', m['key']
        assert m['page_url'].endswith('-101/') and pathlib.Path(m['file']).name == 'clip.mp4', m
        assert r['search']['video']['stock'] == [{'round': 1, 'source': 'pexels', 'used': True, 'searches': 2, 'kept': 2}], r['search']

        # a shot whose plan does not allow stock footage: Pexels is not asked, and its pages are not candidates
        calls = len(seen['api'])
        plain = dict(road, shot_id='stock_s02', allowed_sources=['youtube_real'], search_hints=['quiet road at dusk'])
        assert cli('shot.py', 'begin', '--shot', shot_file(plain), env=env)[0] == 0
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and 'stock' not in j and 'pexels' not in j['engines'] and len(seen['api']) == calls, j
        assert j['dropped'] == {'host_not_allowed': 1} and [c['host'] for c in j['candidates']] == ['youtube.com'], j
        assert cli('shot.py', 'finish', '--force', env=env)[0] == 0

        # a rate limit: the next key is not tried, and Pexels is left alone for a while
        env['PEXELS_API_KEY'] = f'{limited}\n{good}\n'
        hot = dict(road, shot_id='stock_s03', allowed_sources=['stock_video', 'youtube_real'],
                   search_hints=['empty highway evening', 'car tail lights dusk'])
        assert cli('shot.py', 'begin', '--shot', shot_file(hot), env=env)[0] == 0
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and j['stock']['used'] is False and j['stock']['reason'] == 'rate_limit' and j['stock']['paused_min'] == 60, j
        assert 'pexels' not in j['engines'] and [c['host'] for c in j['candidates']] == ['youtube.com'], j
        assert [k for k, _q in seen['api'][calls:]] == [limited, limited], 'the second key is not used to get round the limit'
        calls = len(seen['api'])
        rc, j = cli('search.py', '--lane', 'video', '--queries', 'road at night', env=env)
        assert rc == 0 and j['stock'] == {'source': 'pexels', 'used': False, 'reason': 'rate_limit', 'paused_min': 60}, j
        assert len(seen['api']) == calls, 'while paused the service is not asked'
        r = cli('shot.py', 'finish', '--force', env=env)[1]['result']
        assert [x.get('reason') for x in r['search']['video']['stock']] == ['rate_limit', 'rate_limit'], r['search']

        # no key on the machine: nothing changes but one line in the answer
        env.pop('PEXELS_API_KEY')
        (st_dir / 'pexels_block.json').unlink()
        nokey = dict(road, shot_id='stock_s04', allowed_sources=['stock_video', 'youtube_real'], search_hints=['open road sunset'])
        assert cli('shot.py', 'begin', '--shot', shot_file(nokey), env=env)[0] == 0
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and j['stock'] == {'source': 'pexels', 'used': False, 'reason': 'no_key'} and len(seen['api']) == calls, j
        assert cli('shot.py', 'finish', '--force', env=env)[0] == 0

        # A request without an answer is sent once more. (On a Muse machine the first request to Pexels timed out;
        # the two of the shot that ran a minute later were answered at once.)
        env['PEXELS_API_KEY'] = good
        block = st_dir / 'pexels_block.json'
        flaky = dict(road, shot_id='stock_s05', allowed_sources=['stock_video', 'youtube_real'],
                     search_hints=['slow country road evening', 'red car far away'])
        assert cli('shot.py', 'begin', '--shot', shot_file(flaky), env=env)[0] == 0
        rc, j = cli('search.py', '--lane', 'video', env=env)
        got = j['stock']
        assert rc == 0 and (got['used'], got['searches'], got['retried'], got['results']) == (True, 3, 1, 4), got
        assert 'reason' not in got and 'paused_min' not in got, got
        assert sorted(q['query'][0] for _k, q in seen['api'][calls:]) == ['red car far away'] + ['slow country road evening'] * 2
        assert not block.exists(), 'a second try that was answered pauses nothing'
        # one query never gets an answer, the one next to it does: the service is there, so it is not paused
        calls = len(seen['api'])
        rc, j = cli('search.py', '--lane', 'video', '--queries', 'dead end road', 'red car far away', env=env)
        assert rc == 0 and j['stock']['used'] is True and j['stock']['reason'] == 'unreachable', j['stock']
        assert j['stock']['retried'] == 1 and 'paused_min' not in j['stock'] and not block.exists(), j['stock']
        assert [q['query'][0] for _k, q in seen['api'][calls:]] == ['dead end road'] * 2, 'the other query came from the cache'
        # no query gets an answer, twice each: only now is Pexels left alone for a short while
        calls = len(seen['api'])
        rc, j = cli('search.py', '--lane', 'video', '--round', '2', '--queries', 'dead calm lake', 'dead leaves falling', env=env)
        assert rc == 0 and j['stock'] == {'source': 'pexels', 'used': False, 'reason': 'unreachable', 'paused_min': 5,
                                          'retried': 2, **({'detail': j['stock']['detail']} if 'detail' in j['stock'] else {})}, j['stock']
        assert len(seen['api']) == calls + 4 and block.exists(), seen['api'][calls:]
        r = cli('shot.py', 'finish', '--force', env=env)[1]['result']
        assert [(x['used'], x.get('retried'), x.get('reason')) for x in r['search']['video']['stock']] == [
            (True, 1, None), (True, 1, 'unreachable'), (False, 2, 'unreachable')], r['search']['video']['stock']

        # doctor.py's probe: one request without an answer is no verdict there either
        from smflib import pexels
        cfg = C.deep_merge(C.config(), {'video': {'stock': {'pexels': {'url': base}}}})
        old = {k: os.environ.get(k) for k in ('SMF_STATE', 'PEXELS_API_KEY')}
        os.environ.update(SMF_STATE=str(st_dir), PEXELS_API_KEY=good)
        try:
            calls = len(seen['api'])
            d = pexels.doctor(cfg, 'slow river at dawn')
            assert d['ok'] is True and d['results'] == 2 and d['first_try']['error'] == 'unreachable', d
            assert d['file']['ok'] is True and len(seen['api']) == calls + 2 and not block.exists(), d
            d = pexels.doctor(cfg, 'dead of night street')
            assert d['ok'] is False and (d['error'], d['tries']) == ('unreachable', 2) and len(d['seconds']) == 2, d
            assert 'first_try' not in d and 'file' not in d, d
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    finally:
        srv.shutdown()


def test_commands_do_not_write_over_each_other():
    """One command at a time works on a shot. A judgement given while a step is at work waits for the step and is
    then written onto what the step left; a second step is still refused; a lock whose process is gone is nobody's.
    (A rejection given while video_coarse.py laid out another video was written over when that step ended: the result
    of a real shot had one rejected video where there were two.)"""
    import threading
    from smflib import shotstate as SS
    close_active()
    sid = 'lock_s01'
    assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['youtube_real'])))[0] == 0
    lock = SS.shot_dir(sid) / 'command.lock'
    assert not lock.exists(), 'a finished command leaves no lock'
    st = state_of(sid)
    for n in (1, 2):
        st['cands'][f'v0{n}'] = {'cand_id': f'v0{n}', 'lane': 'video', 'state': 'new', 'key': f'yt:LOCKVIDEO0{n}',
                                 'url': f'https://www.youtube.com/watch?v=LOCKVIDEO0{n}', 'title': f'Deck demo {n}',
                                 'host': 'youtube.com', 'engine': 'youtube', 'engines': ['youtube'], 'round': 1}
    put_state(sid, st)

    # a step is at work: this process holds the lock and stands in the state as the running step
    assert SS.take_lock(sid) is None and lock.exists()
    st = state_of(sid)
    st['running'] = {'step': 'video_coarse', 'lane': 'video', 'pid': os.getpid(), 'started': time.time(), 'timeout_s': 90}
    put_state(sid, st)
    t0 = time.monotonic()
    rc, j = cli('search.py', '--lane', 'video')                # another step: refused at once, as before
    assert rc == 3 and j['error'] == 'step_running' and j['running']['step'] == 'video_coarse', j
    assert cli('shot.py', 'finish')[0] == 3 and time.monotonic() - t0 < 15
    got = {}

    def judge():
        got['t0'] = time.monotonic()
        got['answer'] = cli('shot.py', 'judge', '--cand', 'v02', '--stage', 'coarse', '--reject', 'WRONG_SUBJECT',
                            '--obs', 'a repair video')
        got['t1'] = time.monotonic()

    th = threading.Thread(target=judge)
    th.start()
    time.sleep(2.0)
    assert 'answer' not in got, 'the judgement waits for the step'
    st = state_of(sid)                                          # the step ends: its own change, then the lock
    assert st['cands']['v02']['state'] == 'new'
    st['cands']['v01']['coarse'] = {'mode': 'storyboard'}
    st['running'] = None
    put_state(sid, st)
    SS.release()
    th.join(60)
    rc, j = got['answer']
    assert rc == 0 and got['t1'] - got['t0'] >= 1.5, got
    st = state_of(sid)
    assert st['cands']['v02']['state'] == 'rejected' and st['cands']['v02']['reject_reason'].startswith('judge:WRONG_SUBJECT'), st['cands']['v02']
    assert st['cands']['v01'].get('coarse') == {'mode': 'storyboard'}, 'what the step wrote is still there'
    assert not lock.exists()

    # a short command in front of a step: the step waits for it, then runs (and here finds SearXNG down)
    assert SS.take_lock(sid) is None
    threading.Timer(1.5, SS.release).start()
    t0 = time.monotonic()
    rc, j = cli('search.py', '--lane', 'video')
    assert rc == 1 and j['error'] == 'searxng_down' and time.monotonic() - t0 >= 1.2, j
    # the lock of a process that is gone, and one older than any command, are taken over
    lock.write_text(json.dumps({'pid': 2 ** 22 + 4321, 't': time.time()}), encoding='utf-8')
    t0 = time.monotonic()
    assert cli('shot.py', 'status')[0] == 0 and time.monotonic() - t0 < 10 and not lock.exists()
    lock.write_text(json.dumps({'pid': os.getpid(), 't': time.time() - 3600}), encoding='utf-8')
    old = time.time() - 3600
    os.utime(lock, (old, old))
    assert cli('shot.py', 'status')[0] == 0 and not lock.exists()
    # looking at a state (tick=False) takes no lock
    assert SS.load(sid, tick=False).sid == sid and not lock.exists()
    assert cli('shot.py', 'finish', '--force')[0] == 0


def test_addresses_that_are_not_plain_ascii():
    """Search engines hand out addresses as people wrote them: a page named in Cyrillic or Japanese, a file name with
    a blank. They go out percent-encoded, in the request line and in `Referer`. (In a real shot a thumbnail was lost
    with "UnicodeEncodeError: 'latin-1' codec can't encode characters": the address of its page was sent as it was.)"""
    try:
        from PIL import Image  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import http.server
    import threading
    close_active()
    plain = 'https://example.org/a/b.jpg?x=1&y=%20z#top'
    assert C.wire_url(plain) == plain and C.wire_url('') == ''
    assert C.wire_url('https://example.org/магазин/дека 1.jpg') \
        == 'https://example.org/%D0%BC%D0%B0%D0%B3%D0%B0%D0%B7%D0%B8%D0%BD/%D0%B4%D0%B5%D0%BA%D0%B0%201.jpg'
    assert C.wire_url('https://example.org/p?q=カセット&n=%E3%82%AB') == 'https://example.org/p?q=%E3%82%AB%E3%82%BB%E3%83%83%E3%83%88&n=%E3%82%AB', \
        'what is escaped already is not escaped again'
    assert C.wire_url('http://bücher.example:8080/straße') == 'http://xn--bcher-kva.example:8080/stra%C3%9Fe'
    assert C.wire_url(' https://example.org/a b ') == 'https://example.org/a%20b'
    heads = C.wire_headers({'Referer': 'https://example.org/кассета', 'Accept': '*/*', 'X-Note': 'déjà — vu'})
    assert heads == {'Referer': 'https://example.org/%D0%BA%D0%B0%D1%81%D1%81%D0%B5%D1%82%D0%B0', 'Accept': '*/*',
                     'X-Note': 'déjà  vu'}, heads
    for value in heads.values():
        value.encode('latin-1')

    pic, other, seen = _jpeg(_blocks(320, 240, 33)), _jpeg(_blocks(320, 240, 34)), []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers.get('Referer')))
            body = other if self.path.endswith('2.jpg') else pic      # two pictures: the same one twice is one candidate
            self.send_response(200)
            self.send_header('Content-Type', 'image/jpeg')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f'http://127.0.0.1:{srv.server_address[1]}'
        page = 'https://example.org/магазин/кассетная-дека-1976'
        raw, _final, ctype = C.http_get(f'{base}/фото/дека 1.jpg?вид=спереди', timeout=5, headers={'Referer': page})
        assert raw == pic and ctype == 'image/jpeg'
        path, referer = seen[-1]
        assert path == '/%D1%84%D0%BE%D1%82%D0%BE/%D0%B4%D0%B5%D0%BA%D0%B0%201.jpg?%D0%B2%D0%B8%D0%B4=%D1%81%D0%BF%D0%B5%D1%80%D0%B5%D0%B4%D0%B8', path
        assert referer == C.wire_url(page) and referer.isascii(), referer

        # the thumbnail step: a candidate whose page is named in another script
        sid = 'wire_s01'
        assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['press_photo'])))[0] == 0
        st = state_of(sid)
        for n, (thumb, page_url) in enumerate(((f'{base}/t1.jpg', page), (f'{base}/миниатюра 2.jpg', 'https://example.org/カセットデッキ/2')), 1):
            st['cands'][f'i{n:02d}'] = {
                'cand_id': f'i{n:02d}', 'lane': 'image', 'state': 'new', 'key': f'img:w{n}', 'title': f'Deck {n}',
                'url': f'https://example.org/full{n}.jpg', 'img_src': f'https://example.org/full{n}.jpg',
                'page_url': page_url, 'thumbnail_src': thumb, 'host': 'example.org', 'engine': 'bing images', 'round': 1}
        put_state(sid, st)
        rc, j = cli('image_thumbs.py')
        assert rc == 0 and (j['thumbnails'], j['failed']) == (2, 0) and not j.get('failed_why'), j
        assert all(r and r.isascii() for _p, r in seen[-2:]), seen[-2:]
        assert state_of(sid)['cands']['i02']['page_url'] == 'https://example.org/カセットデッキ/2', 'what is kept stays as it came'
        assert cli('shot.py', 'finish', '--force')[0] == 0
    finally:
        srv.shutdown()


def test_thumbnails_say_why_and_leave_a_refusing_host_alone():
    """A thumbnail that does not come says why (in the answer and in the candidate). A host that answers 429 with a
    short Retry-After is asked once more after that delay; one that keeps refusing is not asked again in this step.
    (All 29 pictures of the archive engines of a real shot failed with nothing said: Wikimedia answers a script that
    copies a browser's User-Agent with 429.)"""
    try:
        from PIL import Image  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import http.server
    import threading
    close_active()
    pic = _jpeg(_blocks(320, 240, 21))
    asked, count = {'closed': 0, 'flaky': 0, 'odd': 0}, threading.Lock()
    # what else comes in place of a thumbnail: a picture cut short, a refusal with a reason, a web page, nothing
    odd = {'/cut.jpg': (200, 'image/jpeg', pic[:len(pic) // 2]),
           '/gone.jpg': (424, 'application/json', b'{"detail":"Thumbnail unavailable from provider."}'),
           '/page.jpg': (200, 'text/html; charset=utf-8', b'<!doctype html><html><body>sign in</body></html>')}

    def server(kind):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                with count:
                    asked[kind] += 1
                    n = asked[kind]
                if kind == 'odd':
                    if self.path not in odd:             # /drop.jpg: the line is closed without an answer
                        self.close_connection = True
                        return
                    code, ctype, body = odd[self.path]
                    self.send_response(code)
                    self.send_header('Content-Type', ctype)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                refuse = kind == 'closed' or n == 1
                body = b'Too many requests' if refuse else pic
                self.send_response(429 if refuse else 200)
                if refuse:
                    self.send_header('Retry-After', '10' if kind == 'closed' else '1')
                self.send_header('Content-Type', 'text/html' if refuse else 'image/jpeg')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    closed, flaky, other = server('closed'), server('flaky'), server('odd')
    try:
        sid = 'thumbs_s01'
        assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['press_photo'])))[0] == 0
        st = state_of(sid)
        hosts = {'closed': f'127.0.0.1:{closed.server_address[1]}', 'flaky': f'127.0.0.1:{flaky.server_address[1]}',
                 'odd': f'127.0.0.1:{other.server_address[1]}'}
        names = [('closed', f't{n}.jpg') for n in range(1, 7)] + [('flaky', 't7.jpg')] \
            + [('odd', x) for x in ('cut.jpg', 'gone.jpg', 'page.jpg', 'drop.jpg')]
        for n, (kind, name) in enumerate(names, 1):
            st['cands'][f'i{n:02d}'] = {
                'cand_id': f'i{n:02d}', 'lane': 'image', 'state': 'new', 'key': f'img:t{n}', 'title': f'Record shop {n}',
                'url': f'https://a.org/full{n}.jpg', 'img_src': f'https://a.org/full{n}.jpg', 'page_url': 'https://a.org/page',
                'thumbnail_src': f'http://{hosts[kind]}/{name}', 'host': 'a.org', 'engine': 'wikicommons.images', 'round': 1}
        put_state(sid, st)
        rc, j = cli('image_thumbs.py')
        assert rc == 0 and (j['thumbnails'], j['failed']) == (1, 10) and j['candidates'][0]['id'] == 'i07', j
        why = j['failed_why']
        refusals = {k: v for k, v in why.items() if k.startswith(hosts['closed'])}
        assert set(refusals) == {f"{hosts['closed']}: HTTP 429", f"{hosts['closed']}: HTTP 429, host not asked again"}, why
        assert sum(refusals.values()) == 6 and why[f"{hosts['closed']}: HTTP 429"] == asked['closed'] <= 4, (why, asked)
        assert asked['flaky'] == 2, 'a short Retry-After is waited out once'
        cands = state_of(sid)['cands']
        reasons = sorted(cands[f'i0{n}']['reject_reason'] for n in range(1, 7))
        assert all(r.startswith('thumbnail_failed:HTTP 429') for r in reasons), reasons
        # an error says what it is, not only its kind; the count's name leaves the numbers out, the candidate keeps them
        said = {k[len(hosts['odd']) + 2:]: v for k, v in why.items() if k.startswith(hosts['odd'])}
        assert said.pop('HTTP 424: Thumbnail unavailable from provider.') == 1, why
        assert said.pop('the server sent a web page (text/html, # bytes)') == 1, why
        assert said.pop('RemoteDisconnected: Remote end closed connection without response') == 1, why
        (cut, n), = said.items()
        assert n == 1 and cut.startswith('# bytes of image/jpeg that Pillow cannot read (OSError: ') and 'truncated' in cut, cut
        assert cands['i08']['reject_reason'].startswith(f'thumbnail_failed:{len(pic) // 2} bytes of image/jpeg that Pillow'), cands['i08']
        assert cands['i10']['reject_reason'] == 'thumbnail_failed:the server sent a web page (text/html, 48 bytes)', cands['i10']
        assert cli('shot.py', 'finish', '--force')[0] == 0
    finally:
        closed.shutdown()
        flaky.shutdown()
        other.shutdown()


def test_thumbnail_from_the_pictures_own_address_and_latest_round_first():
    """A thumbnail that a service makes on demand and does not hand out (Openverse: "HTTP 424, Thumbnail unavailable
    from provider.") is asked for at the picture's own address: on Wikimedia its thumbnail size, by name; elsewhere
    the file. And the sheets show the pictures of the latest search round first, while every hint of the lane counts
    the pictures that were found and not laid out yet. (On a Muse machine every failed thumbnail of four shots was
    Openverse's; in one of them a second round was searched with 36 pictures of the first unread, and none of the
    new round's 56 was looked at.)"""
    try:
        import yaml
        from PIL import Image  # noqa: F401
        import numpy  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import http.server
    import threading
    from smflib import wikimedia as WM
    pics = {name: _jpeg(_blocks(640, 480, seed)) for seed, name in enumerate(('a', 'b', 'shop', 'c', 'd', 'e', 'f', 'g'), 41)}
    seen, lock = {'ov': [], 'src': [], 'wm': []}, threading.Lock()

    def server(kind):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, code, body, ctype):
                self.send_response(code)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with lock:
                    seen[kind].append((self.path, self.headers.get('User-Agent')))
                if kind == 'ov':                         # the thumbnail service: /v1/images/<name>/thumb/
                    name = self.path.split('/')[3]
                    if name.startswith('gone'):
                        return self.answer(424, b'{"detail":"Thumbnail unavailable from provider."}', 'application/json')
                    return self.answer(200, pics[name], 'image/jpeg')
                if kind == 'wm':
                    return self.answer(200, pics['shop'], 'image/jpeg')
                stem = self.path.rsplit('/', 1)[-1].rsplit('.', 1)[0]
                if stem in pics:
                    return self.answer(200, pics[stem], 'image/jpeg')
                self.send_error(404)

        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    servers = {k: server(k) for k in seen}
    host = {k: f'127.0.0.1:{s.server_address[1]}' for k, s in servers.items()}
    OV, SRC, WMH = (f'http://{host[k]}' for k in ('ov', 'src', 'wm'))
    try:
        st_dir = TMP / 'state_own_address'
        st_dir.mkdir()
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': 'http://127.0.0.1:9'}, 'result': {'min_media': 1},
            'image': {'thumb_fallback': {'hosts': [host['ov']]}}, 'wikimedia': {'hosts': [host['wm']]}}), encoding='utf-8')
        env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_own_address'))

        def state(sid, new=None):
            p = st_dir / 'shots' / sid / 'state.json'
            if new is not None:
                C.write_json(p, new)
            return C.read_json(p)

        def cand(n, thumb, src, rnd=1):
            return {'cand_id': f'i{n:02d}', 'lane': 'image', 'state': 'new', 'key': f'img:own{n}', 'title': f'Record shop {n}',
                    'url': src, 'img_src': src, 'page_url': 'https://a.org/page', 'thumbnail_src': thumb, 'host': 'a.org',
                    'engine': 'openverse', 'engines': ['openverse'], 'round': rnd}

        # ---- the picture's own address
        sid = 'own_s01'
        assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['press_photo'])), env=env)[0] == 0
        st = state(sid)
        rows = [(f'{OV}/v1/images/a/thumb/', f'{SRC}/photos/a.jpg'),             # the service hands it out
                (f'{OV}/v1/images/gone1/thumb/', f'{SRC}/photos/b.jpg'),         # it does not: the file itself
                (f'{OV}/v1/images/gone2/thumb/', f'{WMH}/wikipedia/commons/7/76/Shop.jpg'),   # … on Wikimedia: its thumbnail size
                (f'{OV}/v1/images/gone3/thumb/', f'{SRC}/photos/missing.jpg'),   # neither comes
                (f'{SRC}/thumbs/missing_t.jpg', f'{SRC}/photos/c.jpg')]          # an ordinary thumbnail: no second address
        for n, (thumb, src) in enumerate(rows, 1):
            st['cands'][f'i{n:02d}'] = cand(n, thumb, src)
        state(sid, st)
        rc, j = cli('image_thumbs.py', env=env)
        assert rc == 0 and (j['thumbnails'], j['failed']) == (3, 2) and [c['id'] for c in j['candidates']] == ['i01', 'i02', 'i03'], j
        gone = f"{host['ov']}: HTTP 424: Thumbnail unavailable from provider."
        assert j['own_address'] == {'used': 2, 'because': {gone: 2}}, j['own_address']
        assert j['failed_why'] == {f"{gone}; at its own address ({host['src']}): HTTP 404": 1, f"{host['src']}: HTTP 404": 1}, j['failed_why']
        assert sorted(p for p, _ua in seen['src']) == ['/photos/b.jpg', '/photos/missing.jpg', '/thumbs/missing_t.jpg'], seen['src']
        old = os.environ.get('SMF_STATE')
        os.environ['SMF_STATE'] = str(st_dir)
        try:
            ua = WM.agent(C.config(reload=True))
        finally:
            os.environ['SMF_STATE'] = old
            C.config(reload=True)
        assert seen['wm'] == [('/wikipedia/commons/thumb/7/76/Shop.jpg/330px-Shop.jpg', ua)], seen['wm']
        cands = state(sid)['cands']
        assert cands['i02']['thumb_from'] == 'img_src' and 'thumb_from' not in cands['i01'], cands['i02']
        assert not any('thumb_service_said' in c for c in cands.values())
        assert cands['i04']['reject_reason'] == (f"thumbnail_failed:HTTP 424: Thumbnail unavailable from provider.; at its own "
                                                 f"address ({host['src']}): HTTP 404"), cands['i04']
        assert cli('shot.py', 'finish', '--force', env=env)[0] == 0

        # ---- the latest round first, and the unread pictures in every hint
        sid = 'order_s01'
        assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['press_photo'])), env=env)[0] == 0
        st = state(sid)
        for n, (name, rnd) in enumerate((('c', 1), ('d', 1), ('e', 1), ('f', 2), ('g', 2)), 1):
            st['cands'][f'i{n:02d}'] = cand(n, f'{SRC}/thumbs/{name}.jpg', f'{SRC}/photos/{name}.jpg', rnd)
        st['seq']['i'] = 5
        st['lanes']['image'].update(rounds_done=2, rounds_total=3, started=True)
        state(sid, st)
        rc, j = cli('image_thumbs.py', '--max', 2, env=env)
        assert rc == 0 and [c['id'] for c in j['candidates']] == ['i04', 'i05'] and j['still_unread'] == 3, j
        assert 'Pictures found and not laid out yet: 3 (another image_thumbs.py' in j['next'], j['next']
        rc, j = cli('shot.py', 'shortlist', '--lane', 'image', '--reject-rest', 'WRONG_SUBJECT', env=env)
        assert rc == 0 and j['shortlisted'] == [] and j['still_unread'] == 3, j
        assert j['next'].startswith('pictures found and not laid out yet: 3 (image_thumbs.py shows them, no search needed); or '
                                    'search.py --lane image --queries'), j['next']
        rc, j = cli('image_thumbs.py', '--max', 2, env=env)
        assert rc == 0 and [c['id'] for c in j['candidates']] == ['i01', 'i02'] and j['still_unread'] == 1, j
        rc, j = cli('shot.py', 'shortlist', '--lane', 'image', '--keep', 'i01', env=env)
        assert rc == 0 and j['next'] == 'image_full.py --cand i01' and j['reserve'] == ['i02'], j
        rc, j = cli('image_full.py', env=env)
        assert rc == 0, j
        if j['passed']:                                  # a picture was read and judged unfit
            rc, j = cli('shot.py', 'judge', '--cand', 'i01', '--stage', 'full', '--nf', .2, '--fi', .5, '--eq', .5, '--tf', .5,
                        '--usable-as', 'representative', '--ai-imagery', 'no', '--obs', 'another kind of shop', env=env)
            assert rc == 0 and not j['verdict']['accepted'], j
        hint = j['next']
        assert 'reserve: shot.py shortlist --lane image --keep i02' in hint and 'not laid out yet: 1 (' in hint, hint
        assert hint.index('reserve') < hint.index('not laid out yet') < hint.index('search.py --lane image'), hint
        # no round is left: the hint no longer names a search
        st = state(sid)
        st['lanes']['image']['rounds_done'] = 3
        state(sid, st)
        rc, j = cli('shot.py', 'shortlist', '--lane', 'image', '--reject', 'i02:WRONG_SUBJECT', env=env)
        assert rc == 0 and 'not laid out yet: 1 (' in j['next'] and 'search.py' not in j['next'], j
        assert cli('shot.py', 'finish', '--force', env=env)[0] == 0
    finally:
        for srv in servers.values():
            srv.shutdown()


def test_wikimedia_is_asked_by_name():
    """What Wikimedia's robot policy asks of a script: its own name with a contact and never a browser's User-Agent,
    two requests at a time on the whole machine, the pause a 429 names kept by every command, only sizes Wikimedia
    renders, and nothing at all without a contact. (Under the skill's browser-like User-Agent Wikimedia's thumbnail
    host answered every request with 429; asked by name it answered at once.)"""
    try:
        import yaml
        from PIL import Image
        import numpy  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import gzip
    import http.server
    import threading
    import urllib.error
    from smflib import wikimedia as WM
    from smflib import ytdlp as Y
    sys.path.insert(0, str(SCRIPTS))
    import search as S
    close_active()

    # ---- addresses (the shipped config)
    cfg = C.config(reload=True)
    ua = WM.agent(cfg)
    assert ua.startswith('shot_media_finder-bot/') and '(https://github.com/ztaywithme/shot_media_finder) python-urllib/' in ua, ua
    assert 'Mozilla' not in ua and WM.agent(C.deep_merge(cfg, {'wikimedia': {'contact': ' '}})) is None
    assert WM.ours('https://upload.wikimedia.org/x') and WM.ours('//en.wikipedia.org/wiki/X') and WM.ours('https://thumb.wikimedia.org/')
    assert not any(WM.ours(u) for u in ('https://notwikimedia.org/', 'https://a.org/upload.wikimedia.org/x', 'ia:abc', None))
    up = 'https://upload.wikimedia.org/wikipedia/commons'
    o, t = f'{up}/7/76/Old_Shop_%281984%29.jpg', f'{up}/thumb/7/76/Old_Shop_%281984%29.jpg/330px-Old_Shop_%281984%29.jpg'
    assert WM.rendition(o, 330) == t and WM.original(t) == o and WM.original(o) == o
    assert WM.original(t.replace('//upload.', '//thumb.')) == o, 'originals live on the upload host'
    assert WM.tidy(t) == t and WM.tidy(o) == o and WM.tidy(t.replace('330px', '800px')) == t.replace('330px', '500px')
    assert WM.tidy(t.replace('330px', '9000px')) == t.replace('330px', '3840px') and WM.tidy('https://a.org/x/800px-y.jpg').endswith('800px-y.jpg')
    assert WM.thumb_address(o) == t and WM.thumb_address(t.replace('330px', '320px')) == t.replace('330px', '250px')
    assert WM.rendition(f'{up}/a/ab/Map.tif', 1920) == f'{up}/thumb/a/ab/Map.tif/1920px-Map.tif.jpg'
    assert WM.rendition(f'{up}/a/ab/Logo.svg', 1920) is None and WM.thumb_address(f'{up}/a/ab/Logo.svg') == f'{up}/a/ab/Logo.svg'
    long_name = 'L' * 170 + '.png'
    assert WM.rendition(f'{up}/a/ab/{long_name}', 500) == f'{up}/thumb/a/ab/{long_name}/500px-thumbnail.png'
    assert WM.parts('https://commons.wikimedia.org/wiki/File:X.jpg') is None and WM.parts(f'{up}/archive/7/76/2020-X.jpg') is None
    paged = f'{up}/thumb/a/ab/Scan.pdf/page3-800px-Scan.pdf.jpg'
    assert WM.tidy(paged) == paged.replace('800px', '500px') and WM.parts(paged)['prefix'] == 'page3-'

    def tries(w, src=o):
        return [(u.rsplit('/', 1)[-1].split('-')[0], n) for u, n in WM.full_addresses({'img_src': src, 'declared_w': w}, cfg)]
    assert tries(6000) == [('3840px', 'wikimedia 3840px'), ('1920px', 'wikimedia 1920px')], 'no original wider than 3840'
    assert tries(3000) == [('Old_Shop_%281984%29.jpg', 'img_src'), ('1920px', 'wikimedia 1920px')], tries(3000)
    assert tries(900) == [('Old_Shop_%281984%29.jpg', 'img_src')], tries(900)
    assert [n for _u, n in tries(None, t.replace('330px', '800px'))] == ['img_src', 'wikimedia 3840px', 'wikimedia 1920px']
    assert WM.full_addresses({'img_src': f'{up}/a/ab/Logo.svg', 'declared_w': 9000}, cfg) == [(f'{up}/a/ab/Logo.svg', 'img_src')]
    # a test never reaches Wikimedia's own servers: refused before any request
    t0 = time.monotonic()
    try:
        C.http_get(o, timeout=5)
        raise AssertionError('the real host was asked')
    except WM.Refused as e:
        assert str(e) == WM.OFF_HERE and time.monotonic() - t0 < 2

    # ---- a stand-in for Wikimedia's servers, and another host
    shop, busy = _blocks(1600, 1200, 31), _blocks(1600, 1200, 32)
    pics = {'Shop.jpg': (_jpeg(shop), _jpeg(shop.resize((320, 240)))), 'Busy.jpg': (_jpeg(busy), _jpeg(busy.resize((320, 240))))}
    page = b'<html><head><title>File:Shop.jpg</title></head><body>' + b'a shop of records ' * 200 + b'</body></html>'
    seen, lock, state = {'w': [], 'o': []}, threading.Lock(), {'busy': 0, 'other': None}

    def handler(kind):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, code, body, ctype, **headers):
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k.replace('_', '-'), v)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with lock:
                    seen[kind].append({'path': self.path, 'ua': self.headers.get('User-Agent'),
                                       'referer': self.headers.get('Referer'), 'cookie': self.headers.get('Cookie')})
                    if 'Busy.jpg' in self.path:
                        state['busy'] += 1
                    n = state['busy']
                name = self.path.rsplit('/', 1)[-1]
                if kind == 'o':
                    if self.path == '/in':
                        return self.answer(302, b'', 'text/plain', Location=state['wiki'] + '/wikipedia/commons/7/76/Shop.jpg')
                    return self.answer(200, b'landed', 'text/plain')
                if self.path == '/out':
                    return self.answer(302, b'', 'text/plain', Location=state['other'] + '/landed')
                if self.path.startswith('/wiki/'):
                    if 'gzip' in (self.headers.get('Accept-Encoding') or ''):
                        return self.answer(200, gzip.compress(page), 'text/html; charset=UTF-8', Content_Encoding='gzip')
                    return self.answer(200, page, 'text/html; charset=UTF-8')
                if 'Closed.jpg' in self.path or ('Busy.jpg' in self.path and n == 1):
                    return self.answer(429, b'Too many requests', 'text/html',
                                       Retry_After='30' if 'Closed.jpg' in self.path else '1')
                for file, (full, small) in pics.items():
                    if name.endswith(file):
                        return self.answer(200, small if name[:1].isdigit() and int(name.split('px-')[0]) < 1000 else full, 'image/jpeg')
                self.send_error(404)

        srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

    wiki, other = handler('w'), handler('o')
    W, O = (f'http://127.0.0.1:{s.server_address[1]}' for s in (wiki, other))
    state.update(wiki=W, other=O)
    com = f'{W}/wikipedia/commons'
    st_dir, fakes, log = TMP / 'state_wikimedia', ROOT / 'tests' / 'fakes', TMP / 'fake_calls_wikimedia.log'
    st_dir.mkdir()

    def configure(**wm):
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': {'url': 'http://127.0.0.1:9'}, 'result': {'min_media': 1}, 'ytdlp': {'pace_s': 0},
            'tools': {'ytdlp': [sys.executable, str(fakes / 'fake_ytdlp.py')]},
            'wikimedia': {'hosts': [W.split('//')[1]], 'wait_max_s': 3, **wm}}), encoding='utf-8')
        return C.config(reload=True)

    def asked(kind='w'):
        with lock:
            return len(seen[kind])

    old = {k: os.environ.get(k) for k in ('SMF_STATE', 'SMF_OUT', 'SMF_FAKE_LOG', 'SMF_FAKE_BASE')}
    os.environ.update(SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_wikimedia'), SMF_FAKE_LOG=str(log), SMF_FAKE_BASE=W)
    try:
        cfg = configure()
        ua = WM.agent(cfg)
        assert WM.ours(com + '/7/76/Shop.jpg') and not WM.ours(O + '/landed') and not WM.ours('http://127.0.0.1:9/search')

        # by name, without the Referer; a size that is not rendered becomes one that is
        data, _u, ct = C.http_get(f'{com}/thumb/7/76/Shop.jpg/320px-Shop.jpg', headers={'Referer': 'https://a.org/page', 'Cookie': 'a=b'})
        got = seen['w'][-1]
        assert data == pics['Shop.jpg'][1] and ct == 'image/jpeg' and got['path'].endswith('/250px-Shop.jpg'), got
        assert got['ua'] == ua and got['referer'] is None and got['cookie'] is None, got
        # another host gets what it always got
        C.http_get(O + '/landed', headers={'Referer': 'https://a.org/page'})
        assert seen['o'][-1]['ua'] == C.UA and seen['o'][-1]['referer'] == 'https://a.org/page', seen['o'][-1]
        # a page is asked for compressed and comes unpacked
        assert C.http_get(W + '/wiki/File:Shop.jpg')[0] == page
        # the name does not leave Wikimedia with a redirect, and a redirect onto it is asked by name
        assert C.http_get(W + '/out')[0] == b'landed' and seen['o'][-1]['ua'] == C.UA, seen['o'][-1]
        assert C.http_get(O + '/in')[0] == pics['Shop.jpg'][0] and seen['w'][-1]['ua'] == ua and seen['o'][-1]['ua'] == C.UA

        # 429 with a short Retry-After: the pause is the machine's; a call that has the patience waits it out
        try:
            C.http_get(com + '/a/ab/Busy.jpg')
            raise AssertionError('429 expected')
        except urllib.error.HTTPError as e:
            assert e.code == 429
        assert 0 < WM.paused() <= 1.0 and (st_dir / 'wikimedia' / 'pause.json').exists()
        n = asked()
        try:
            C.http_get(com + '/7/76/Shop.jpg')
            raise AssertionError('asked during the pause')
        except WM.Refused as e:
            assert 'pause' in str(e) and asked() == n, e
        t0 = time.monotonic()
        assert C.http_get(com + '/a/ab/Busy.jpg', patience=3)[0] == pics['Busy.jpg'][0] and time.monotonic() - t0 >= 0.4
        # … with a long one: nobody asks before it is over, patience or not
        try:
            C.http_get(com + '/a/ab/Closed.jpg')
            raise AssertionError('429 expected')
        except urllib.error.HTTPError as e:
            assert e.code == 429
        n = asked()
        assert 25 < WM.paused() <= 30
        try:
            C.http_get(com + '/7/76/Shop.jpg', patience=30)
            raise AssertionError('asked during the pause')
        except WM.Refused:
            assert asked() == n
        r, blocked = Y.call(W + '/wiki/File:Clip.webm', ['-J'], 30, cfg)        # yt-dlp is not started either
        assert r['rc'] == 1 and 'pause' in r['err'] and not blocked and not log.exists(), r
        WM.forget()

        # two at a time on the whole machine
        a, b = WM._take(2, time.monotonic() + 1), WM._take(2, time.monotonic() + 1)
        assert a and b and a != b and WM._take(2, time.monotonic() + 0.3) is None
        n, t0 = asked(), time.monotonic()
        try:
            C.http_get(com + '/7/76/Shop.jpg', timeout=3)
            raise AssertionError('a third request went out')
        except WM.Refused as e:
            assert 'at work' in str(e) and asked() == n and time.monotonic() - t0 < 3, e
        WM._give(a)
        assert C.http_get(com + '/7/76/Shop.jpg', timeout=3)[0] == pics['Shop.jpg'][0]
        WM._give(b)
        for i in (0, 1):                             # places of a process that is gone are nobody's
            (st_dir / 'wikimedia' / f'slot{i}.lock').write_text(json.dumps({'pid': 2 ** 22 + 4321, 't': time.time()}), encoding='utf-8')
        assert C.http_get(com + '/7/76/Shop.jpg', timeout=3)[0] and not list((st_dir / 'wikimedia').glob('slot*.lock'))

        # yt-dlp on a Wikimedia page: under the same name, in place of the headers it copies from a browser
        r, blocked = Y.call(W + '/wiki/File:Clip.webm', ['-J'], 30, cfg)
        sent = json.loads(log.read_text(encoding='utf-8').splitlines()[-1])
        assert r['rc'] == 0 and sent[sent.index('--add-headers') + 1] == f'User-Agent:{ua}', sent
        assert not list((st_dir / 'wikimedia').glob('slot*.lock')), 'the place is given back'
        plain = C.deep_merge(cfg, {'tools': {'ytdlp': None}})
        cmd = Y.cli(plain, ['-J', 'u'], agent=ua)
        spec = json.loads(cmd[cmd.index('--smf-headers') + 1])
        assert spec == {'drop': ['Sec-Fetch-Mode', 'Accept-Language'], 'set': {'User-Agent': ua, 'Accept': '*/*'}}, spec
        assert '--smf-headers' not in Y.cli(plain, ['-J', 'https://vimeo.com/1']), 'other sites keep yt-dlp as it was'

        # ---- the steps of a shot
        with lock:
            state['busy'] = 0
        sid = 'wikimedia_s01'
        assert cli('shot.py', 'begin', '--shot', shot_file(dict(SHOT, shot_id=sid, allowed_sources=['press_photo'])))[0] == 0
        st = state_of(sid)
        common = {'lane': 'image', 'state': 'new', 'host': 'upload.wikimedia.org', 'engine': 'wikicommons.images',
                  'engines': ['wikicommons.images'], 'round': 1, 'page_url': W + '/wiki/File:Shop.jpg'}
        st['cands']['i01'] = dict(common, cand_id='i01', key='img:shop', title='Record shop', url=com + '/7/76/Shop.jpg',
                                  img_src=com + '/7/76/Shop.jpg', declared_w=6000, declared_h=4500,
                                  thumbnail_src=f'{com}/thumb/7/76/Shop.jpg/330px-Shop.jpg')
        # no thumbnail address: the thumbnail size is asked for, never the original in its place
        st['cands']['i02'] = dict(common, cand_id='i02', key='img:busy', title='Busy shop', url=com + '/a/ab/Busy.jpg',
                                  img_src=com + '/a/ab/Busy.jpg', declared_w=1600, declared_h=1200, thumbnail_src=None)
        put_state(sid, st)
        n = asked()
        rc, j = cli('image_thumbs.py')
        assert rc == 0 and (j['thumbnails'], j['failed'], j['failed_why']) == (2, 0, None), j
        paths = sorted(x['path'] for x in seen['w'][n:])
        assert paths == ['/wikipedia/commons/thumb/7/76/Shop.jpg/330px-Shop.jpg'] + ['/wikipedia/commons/thumb/a/ab/Busy.jpg/330px-Busy.jpg'] * 2, paths
        assert all(x['ua'] == ua and x['referer'] is None for x in seen['w'][n:]), seen['w'][n:]
        assert cli('shot.py', 'shortlist', '--lane', 'image', '--keep', 'i01,i02')[0] == 0
        n = asked()
        rc, j = cli('image_full.py')
        got = {r['id']: r for r in j['images']}
        assert rc == 0 and sorted(j['passed']) == ['i01', 'i02'], j
        # the original said to be 6000 px wide is taken at 3840 px; the smaller one is the original itself
        assert (got['i01']['fetched_from'], got['i02']['fetched_from']) == ('wikimedia 3840px', 'img_src'), got
        paths = sorted(x['path'] for x in seen['w'][n:])
        assert paths == ['/wikipedia/commons/a/ab/Busy.jpg', '/wikipedia/commons/thumb/7/76/Shop.jpg/3840px-Shop.jpg'], paths
        assert all(x['ua'] == ua and x['referer'] is None for x in seen['w'][n:])
        assert Image.open(got['i01']['view']).size == (1280, 960)

        # ---- without a contact nothing is asked of Wikimedia
        cfg = configure(contact='')
        n, calls = asked(), len(log.read_text(encoding='utf-8').splitlines())
        assert WM.agent(cfg) is None and WM.state_word(cfg).startswith('no contact')
        try:
            C.http_get(com + '/7/76/Shop.jpg')
            raise AssertionError('asked without a contact')
        except WM.Refused as e:
            assert str(e) == WM.NO_CONTACT
        r, blocked = Y.call(W + '/wiki/File:Clip.webm', ['-J'], 30, cfg)
        assert r['rc'] == 1 and r['err'] == WM.NO_CONTACT and Y.last_call()['attempts'] == ['direct: not asked'], r
        assert asked() == n and len(log.read_text(encoding='utf-8').splitlines()) == calls
        shot = dict(SHOT, allowed_sources=['commons'])
        groups = S.round_groups(cfg, 'image', shot) + S.round_groups(cfg, 'video', shot)
        assert not any(e.startswith('wikicommons') for g in groups for e in g['engines']), groups
        full = S.round_groups(C.deep_merge(cfg, {'wikimedia': {'contact': 'x'}}), 'image', shot)
        assert full[0]['name'] == 'archive' and 'wikicommons.images' in full[0]['engines'], full
        rows = [{'engine': 'bing images', 'title': 'A shop', 'img_src': com + '/7/76/Shop.jpg', 'url': 'https://a.org/p'},
                {'engine': 'bing images', 'title': 'A shop', 'img_src': 'https://a.org/s.jpg', 'url': 'https://a.org/q',
                 'thumbnail_src': f'{com}/thumb/7/76/Shop.jpg/330px-Shop.jpg'},
                {'engine': 'bing images', 'title': 'Another', 'img_src': 'https://a.org/t.jpg', 'url': 'https://a.org/r'}]
        kept, _count, dropped = searx.process(rows, 'image', 5, {}, None, set())
        assert [c['img_src'] for c in kept] == ['https://a.org/t.jpg'] and dropped == {'wikimedia_no_contact': 2}, dropped
        kept, _count, dropped = searx.process([{'engine': 'wikicommons.videos', 'title': 'A clip', 'url': W + '/wiki/File:Clip.webm'}],
                                              'video', 5, {}, None, set(), allowed_hosts=['127.0.0.1'])
        assert not kept and dropped == {'wikimedia_no_contact': 1}, dropped
        # a thumbnail step that still holds such a candidate says why it is not fetched, once, and asks nothing
        st = state_of(sid)
        for n_ in (3, 4):
            st['cands'][f'i0{n_}'] = dict(common, cand_id=f'i0{n_}', key=f'img:x{n_}', title=f'Shop {n_}',
                                          url=f'{com}/7/76/X{n_}.jpg', img_src=f'{com}/7/76/X{n_}.jpg', thumbnail_src=None)
        put_state(sid, st)
        rc, j = cli('image_thumbs.py')
        assert rc == 1 and j['error'] == 'no_thumbnails' and j['failed_why'] == {f"{W.split('//')[1]}: {WM.NO_CONTACT}": 2}, j
        assert asked() == n
        rc, j = cli('search.py', '--lane', 'image')
        assert j.get('error') == 'searxng_down' or j.get('wikimedia') == WM.NO_CONTACT, j
        assert cli('shot.py', 'finish', '--force')[0] == 0
    finally:
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        C.config(reload=True)
        wiki.shutdown()
        other.shutdown()


def test_searxng_that_is_not_running_is_started():
    """Nothing listens on SearXNG's port → search.py starts it (here: a command of the test's own config that brings
    up a server on that port) and asks the round's queries again; the answer and the result say so. With
    `searxng.autostart: false`, or when the start fails, the round is what it was before: searxng_down.
    (In a run of five shots SearXNG went down between two of them; the fifth shot was searched without it.)"""
    try:
        import yaml
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import signal
    import socket
    close_active()
    with socket.socket() as probe:                     # a port nothing listens on
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    work = TMP / 'searxng_start'
    work.mkdir()
    (work / 'server.py').write_text(
        'import http.server, json, sys\n'
        'class H(http.server.BaseHTTPRequestHandler):\n'
        '    def log_message(self, *a):\n        pass\n'
        '    def do_GET(self):\n'
        '        body = json.dumps({"results": [{"engine": "youtube", "url": "https://www.youtube.com/watch?v=STARTED0001",\n'
        '                                        "title": "1980s living room stereo system", "length": "4:00"}],\n'
        '                           "unresponsive_engines": []}).encode()\n'
        '        self.send_response(200)\n'
        '        self.send_header("Content-Type", "application/json")\n'
        '        self.send_header("Content-Length", str(len(body)))\n'
        '        self.end_headers()\n'
        '        self.wfile.write(body)\n'
        'http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()\n', encoding='utf-8')
    (work / 'start.py').write_text(
        'import os, pathlib, socket, subprocess, sys, time\n'
        'here = pathlib.Path(__file__).resolve().parent\n'
        '(here / "calls.log").open("a").write("start\\n")\n'
        'if (here / "broken").exists():\n'
        '    sys.exit("searxng: not installed here")\n'
        'flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0\n'
        'p = subprocess.Popen([sys.executable, str(here / "server.py"), sys.argv[1]], stdin=subprocess.DEVNULL,\n'
        '                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags,\n'
        '                     start_new_session=os.name != "nt")\n'
        '(here / "server.pid").write_text(str(p.pid))\n'
        'for _ in range(100):\n'
        '    try:\n'
        '        socket.create_connection(("127.0.0.1", int(sys.argv[1])), 0.3).close()\n'
        '        sys.exit(0)\n'
        '    except OSError:\n'
        '        time.sleep(0.1)\n'
        'sys.exit(1)\n', encoding='utf-8')
    calls = work / 'calls.log'
    st_dir = TMP / 'state_searxng_start'
    st_dir.mkdir()

    def config(**searxng):
        (st_dir / 'config.local.yml').write_text(yaml.safe_dump({
            'searxng': dict({'url': f'http://127.0.0.1:{port}', 'query_gap_s': 0,
                             'start_cmd': [sys.executable, str(work / 'start.py'), str(port)]}, **searxng),
            'result': {'min_media': 1},
            'video': {'youtube_backup': {'enabled': False}, 'google_backup': {'enabled': False}}}), encoding='utf-8')

    env = dict(os.environ, SMF_STATE=str(st_dir), SMF_OUT=str(TMP / 'out_searxng_start'))
    try:
        shot = dict(SHOT, shot_id='start_s01', allowed_sources=['youtube_real'])
        assert cli('shot.py', 'begin', '--shot', shot_file(shot), env=env)[0] == 0
        # switched off: left down, an error as before, and nothing was run
        config(autostart=False)
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 1 and j['error'] == 'searxng_down' and 'start' not in j and not calls.exists(), j
        # the start fails: the same error, and it says what the start came to
        config()
        (work / 'broken').write_text('x')
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 1 and j['error'] == 'searxng_down' and j['start']['started'] is False, j
        assert j['start']['was'] == 'not running' and 'not installed' in j['start']['said'], j
        assert calls.read_text().count('start') == 1
        # it starts: the queries are asked again and the round is a round
        (work / 'broken').unlink()
        rc, j = cli('search.py', '--lane', 'video', env=env)
        assert rc == 0 and j['new_candidates'] == 1 and j['errors'] is None, j
        assert j['searxng']['was'] == 'not running' and j['searxng']['started'] is True, j['searxng']
        assert calls.read_text().count('start') == 2
        # it runs now: the next round starts nothing
        rc, j = cli('search.py', '--lane', 'video', '--queries', 'hi-fi stack', env=env)
        assert rc == 0 and 'searxng' not in j and calls.read_text().count('start') == 2, j
        r = cli('shot.py', 'finish', '--force', env=env)[1]['result']
        assert [(x['round'], x['was'], x['started']) for x in r['search']['video']['searxng']] == [(1, 'not running', True)], r['search']
    finally:
        pid = (work / 'server.pid').read_text().strip() if (work / 'server.pid').exists() else ''
        if pid.isdigit():
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass


def test_query_names_only_its_engines():
    """SearXNG adds every enabled engine of a category named next to an engine list, so the two never go together."""
    import urllib.parse
    seen = []
    real = C.http_get

    def fake_get(url, **_kw):
        seen.append(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query))
        return b'{"results": []}', url, 'application/json'

    C.http_get = fake_get
    try:
        searx.query('http://127.0.0.1:9', 'diner 1965', 'images', ['bing images', 'brave.images'])
        searx.query('http://127.0.0.1:9', 'diner 1965', 'images')
    finally:
        C.http_get = real
    assert seen[0]['engines'] == ['bing images,brave.images'] and 'categories' not in seen[0], seen[0]
    assert seen[1]['categories'] == ['images'] and 'engines' not in seen[1], seen[1]


def test_ytdlp_certificates():
    """yt-dlp starts on the machine's CA store, switches to the list that works and remembers it; when neither list
    trusts the network, YouTube counts as blocked (cause: tls) and is not asked again during the cooldown."""
    import copy
    from smflib import ytdlp as Y
    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='auto', fallback_clients=[])
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    log = TMP / 'fake_ca.log'
    certs, block = C.state_dir() / 'yt_certs.json', C.state_dir() / 'yt_block.json'
    keep = {k: os.environ.get(k) for k in ('SMF_FAKE_CA', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')}
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))

    def calls():
        return len(log.read_text(encoding='utf-8').splitlines()) if log.exists() else 0

    try:
        certs.unlink(missing_ok=True)
        block.unlink(missing_ok=True)
        assert Y.ca_source(cfg) == 'system' and 'no-certifi' in Y.cli(cfg, [])

        os.environ['SMF_FAKE_CA'] = 'system'                 # a network that re-signs TLS; its CA is in the system store
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and not blocked and calls() == 1 and not certs.exists(), (r['err'], calls())
        assert r['attempts'] == ['direct: ok'], r['attempts']

        os.environ['SMF_FAKE_CA'] = 'certifi'                # a machine whose own store is unusable
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and not blocked and calls() == 3, (r['err'], calls())
        assert Y.ca_source(cfg) == 'certifi' and 'no-certifi' not in Y.cli(cfg, []), C.read_json(certs)

        os.environ['SMF_FAKE_CA'] = 'system'                 # …and back: the remembered choice is corrected again
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and Y.ca_source(cfg) == 'system' and calls() == 5, (r['err'], calls())

        os.environ['SMF_FAKE_CA'] = 'none'                   # neither list trusts what the network presents
        r, blocked = Y.call(url, meta, 30, cfg)
        text = Y.err_text(r)
        assert r['rc'] != 0 and blocked and calls() == 7, (r, calls())
        assert text.startswith('tls_untrusted: ERROR: [youtube]') and 'please report' not in text, text
        assert Y.block_why() == 'tls' and Y.ca_source(cfg) == 'system' and r['attempts'] == ['direct: tls_untrusted']
        r, blocked = Y.call(url, meta, 30, cfg)              # cooldown: answered without running yt-dlp
        assert blocked and calls() == 7 and Y.err_text(r).startswith('tls_untrusted'), (r, calls())
        assert r['attempts'] == ['direct: skipped (cooldown)'], r['attempts']
        j, err, blocked = Y.info(url, 'yt:CERTTEST0001', 30, cfg)
        assert j is None and blocked and err.startswith('tls_untrusted'), (j, err)

        block.unlink()
        fixed = copy.deepcopy(cfg)
        fixed['ytdlp']['ca_certs'] = 'certifi'               # a fixed setting is never overruled
        os.environ['SMF_FAKE_CA'] = 'system'
        r, blocked = Y.call(url, meta, 30, fixed)
        assert r['rc'] != 0 and blocked and calls() == 8 and Y.ca_source(cfg) == 'system', (r, calls())

        block.unlink()                                       # another host: an error, not a YouTube block
        os.environ['SMF_FAKE_CA'] = 'none'
        r, blocked = Y.call('https://vimeo.com/123456', meta, 30, cfg)
        assert r['rc'] != 0 and not blocked and not block.exists()
        assert Y.err_text({'rc': 1, 'err': 'WARNING: x\nERROR: Video unavailable\n', 'timed_out': False}) == 'ERROR: Video unavailable'
        assert Y.err_text({'rc': 1, 'err': '', 'timed_out': True}) == 'timeout'

        os.environ['SMF_FAKE_CA'] = 'system'                 # the bot check is a different block: cause ip
        r, blocked = Y.call('https://www.youtube.com/watch?v=BLOCKEDVID1', meta, 30, cfg)
        assert r['rc'] != 0 and blocked and Y.block_why() == 'ip' and r['attempts'] == ['direct: bot_check'], r
        assert Y.err_text(r).startswith('ERROR: [youtube] x: Sign in to confirm'), Y.err_text(r)
        block.unlink()

        extra = copy.deepcopy(cfg)                           # ytdlp.extra_args goes into every call, before the request
        extra['ytdlp']['extra_args'] = ['--extractor-args', 'youtube:player_client=android_vr']
        cmd = Y.cli(extra, ['-J', url])
        assert cmd[-4:] == ['--extractor-args', 'youtube:player_client=android_vr', '-J', url], cmd
    finally:
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        certs.unlink(missing_ok=True)
        block.unlink(missing_ok=True)


def test_ytdlp_client_fallback():
    """YouTube's bot check on the default clients moves on to ytdlp.fallback_clients; the client that answers is
    remembered. An answer about the video itself never triggers another client, and never counts as a block."""
    import copy
    from smflib import ytdlp as Y
    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    log = TMP / 'fake_client.log'
    remembered, block = C.state_dir() / 'yt_client.json', C.state_dir() / 'yt_block.json'
    keep = {k: os.environ.get(k) for k in ('SMF_FAKE_CLIENT', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')}
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))

    def logged():
        return [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []

    try:
        remembered.unlink(missing_ok=True)
        block.unlink(missing_ok=True)
        assert Y.client_order(cfg) == [None, 'web_embedded']

        os.environ['SMF_FAKE_CLIENT'] = 'default'            # a machine YouTube does not refuse: one call, no client named
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: ok'] and len(logged()) == 1, r['attempts']
        assert not any('player_client' in a for a in logged()[0]) and Y.client_now() is None

        os.environ['SMF_FAKE_CLIENT'] = 'web_embedded'       # a Muse machine: the default clients get the bot check
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and not blocked and r['attempts'] == ['direct: bot_check', 'direct web_embedded: ok'], r['attempts']
        assert Y.client_now() == 'web_embedded' and not block.exists() and len(logged()) == 3
        r, blocked = Y.call(url, meta, 30, cfg)              # remembered: asked first, one call
        assert r['attempts'] == ['direct web_embedded: ok'] and len(logged()) == 4, r['attempts']
        assert 'youtube:player_client=web_embedded' in logged()[-1]

        r, blocked = Y.call('https://www.youtube.com/watch?v=NOEMBED0001', meta, 30, cfg)   # embedding switched off
        assert r['rc'] != 0 and not blocked and r['attempts'] == ['direct web_embedded: error'], r['attempts']
        assert len(logged()) == 5 and not block.exists() and Y.err_text(r) == 'ERROR: [youtube] x: This video is unavailable'

        os.environ['SMF_FAKE_CLIENT'] = 'default'            # the IP is no longer refused: back to the default clients
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct web_embedded: bot_check', 'direct: ok'], r['attempts']
        assert Y.client_now() is None and Y.client_order(cfg) == [None, 'web_embedded']

        os.environ['SMF_FAKE_CLIENT'] = 'nobody'             # every client refused: now it is a block, with a cooldown
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] != 0 and blocked and Y.block_why() == 'ip', r
        assert r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check'], r['attempts']
        before = len(logged())
        r, blocked = Y.call(url, meta, 30, cfg)
        assert blocked and len(logged()) == before and r['attempts'] == ['direct: skipped (cooldown)']

        block.unlink()                                       # another host is never asked with a YouTube client
        os.environ.pop('SMF_FAKE_CLIENT')
        r, blocked = Y.call('https://vimeo.com/123456', meta, 30, cfg)
        assert r['rc'] == 0 and not any('player_client' in a for a in logged()[-1]), logged()[-1]
    finally:
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        remembered.unlink(missing_ok=True)
        block.unlink(missing_ok=True)


def test_ytdlp_client_that_breaks():
    """A player client that dies inside yt-dlp says nothing about the video: the next client is asked. It is a block
    only when the bot check answered another client. doctor then finds a client that works and the machine keeps it.
    (A Muse machine, 2026-12-02: the remembered web_embedded died with KeyError('INNERTUBE_CONTEXT') on every video.)"""
    try:
        from PIL import Image  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import copy
    import doctor as D
    from smflib import ytdlp as Y
    fakes = ROOT / 'tests' / 'fakes'
    glob = C.config()
    keep_tools = {k: list(glob['tools'][k]) for k in ('ffmpeg', 'ffprobe')}
    glob['tools'].update(ffmpeg=[sys.executable, str(fakes / 'fake_ff.py'), 'ffmpeg'],
                         ffprobe=[sys.executable, str(fakes / 'fake_ff.py'), 'ffprobe'])
    cfg = copy.deepcopy(glob)
    cfg['tools']['ytdlp'] = [sys.executable, str(fakes / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    remembered, block = C.state_dir() / 'yt_client.json', C.state_dir() / 'yt_block.json'
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ['SMF_FAKE_BASE'] = 'http://127.0.0.1:9'
    real_others = D.other_clients
    try:
        block.unlink(missing_ok=True)
        # the remembered client breaks, the default clients answer: one extra call, then the default ones come first again
        Y.note_client('web_embedded')
        os.environ['SMF_FAKE_BROKEN'] = 'web_embedded'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and not blocked and r['attempts'] == ['direct web_embedded: client_error', 'direct: ok'], r['attempts']
        assert Y.client_now() is None and not block.exists()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct: ok'], r['attempts']

        # the same while the bot check refuses the default clients: nothing reads YouTube here, and that is a block
        Y.note_client('web_embedded')
        os.environ['SMF_FAKE_CLIENT'] = 'tv_simply'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] != 0 and blocked and Y.block_why() == 'ip', r
        assert r['attempts'] == ['direct web_embedded: client_error', 'direct: bot_check'], r['attempts']
        assert 'also broke inside yt-dlp' in D.youtube_problem({'metadata': False, 'blocked': True, 'attempts': r['attempts']})

        # doctor on that machine: another client is answered. It is remembered, and the probe goes on with it
        D.other_clients = lambda skip=(): ['android_vr', 'tv_simply', 'tv']
        block.unlink()
        y, _timing = D.youtube_probe(cfg)
        assert y['metadata'] and y['client'] == 'tv_simply' and y['learned_client'] == 'tv_simply' and not y['blocked'], y
        assert [c['client'] for c in y['other_clients']] == ['android_vr', 'tv_simply'], y['other_clients']
        assert y['attempts'] == ['direct web_embedded: client_error', 'direct: bot_check', 'direct tv_simply: ok'], y['attempts']
        assert y['section'] and Y.client_now() == 'tv_simply' and Y.client_order(cfg) == ['tv_simply', None, 'web_embedded']
        assert not block.exists(), 'the client that answers ends the cooldown'
        Y.note_block(cfg)                                    # a cooldown from before the doctor run does not stop it
        Y.note_client('web_embedded')
        y, _timing = D.youtube_probe(cfg)
        assert y['metadata'] and y['learned_client'] == 'tv_simply' and y['attempts'][0] == 'direct: skipped (cooldown)', y

        # every client breaks: yt-dlp's trouble, not a refused IP. No cooldown, and the error is yt-dlp's own words
        os.environ.pop('SMF_FAKE_CLIENT')
        os.environ['SMF_FAKE_BROKEN'] = '*'
        Y.note_client('web_embedded')
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] != 0 and not blocked and not block.exists(), r
        assert r['attempts'] == ['direct web_embedded: client_error', 'direct: client_error'], r['attempts']
        said = Y.err_text(r)
        assert said == "ERROR: [youtube] x: An extractor error has occurred. (caused by KeyError('INNERTUBE_CONTEXT'))", said
        why = D.youtube_problem({'metadata': False, 'blocked': False, 'attempts': r['attempts'], 'detail': said})
        assert 'broke inside yt-dlp' in why and 'Update yt-dlp' in why, why
        assert D.broken_clients(r['attempts'] + ['proxy 1 tv: client_error', 'proxy 2: client_error', 'direct mweb: ok',
                                                 'direct ios: bot_check']) == ['default', 'tv', 'web_embedded']

        # an answer about the video still ends the asking at once (its owner switched embedding off)
        os.environ['SMF_FAKE_BROKEN'] = 'nobody'
        r, blocked = Y.call('https://www.youtube.com/watch?v=NOEMBED0001', meta, 30, cfg)
        assert r['rc'] != 0 and not blocked and r['attempts'] == ['direct web_embedded: error'], r['attempts']
    finally:
        D.other_clients = real_others
        glob['tools'].update(keep_tools)
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        remembered.unlink(missing_ok=True)
        block.unlink(missing_ok=True)


def test_download_refused_while_metadata_is_answered():
    """The same client can be answered for metadata and refused for the download. The error then is the refusal's,
    not what a broken client said after it, and every attempt's words are kept. doctor.py video then tries each way
    of downloading on its own. (A Muse machine, 2026-12-02: the section failed, and the report showed only the
    crash of web_embedded.)"""
    try:
        from PIL import Image  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import copy
    import doctor as D
    from smflib import ytdlp as Y
    fakes = ROOT / 'tests' / 'fakes'
    glob = C.config()
    keep_tools = {k: list(glob['tools'][k]) for k in ('ffmpeg', 'ffprobe', 'ytdlp')}
    keep_pace = glob['ytdlp']['pace_s']
    glob['tools'].update(ffmpeg=[sys.executable, str(fakes / 'fake_ff.py'), 'ffmpeg'],
                         ffprobe=[sys.executable, str(fakes / 'fake_ff.py'), 'ffprobe'],
                         ytdlp=[sys.executable, str(fakes / 'fake_ytdlp.py')])
    glob['ytdlp']['pace_s'] = 0
    cfg = copy.deepcopy(glob)
    cfg['ytdlp'].update(ca_certs='system', fallback_clients=['web_embedded'])
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    remembered, block = C.state_dir() / 'yt_client.json', C.state_dir() / 'yt_block.json'
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_DL_REFUSED', 'SMF_FAKE_DL_OK_ROUTE', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG',
             'SMF_FAKE_MAX_SECTION_H')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_BROKEN='web_embedded', SMF_FAKE_DL_REFUSED='default')
    refusal = 'ERROR: unable to download video data: HTTP Error 429: Too Many Requests'
    crash = "ERROR: [youtube] x: An extractor error has occurred. (caused by KeyError('INNERTUBE_CONTEXT'))"
    try:
        remembered.unlink(missing_ok=True)
        block.unlink(missing_ok=True)
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: ok'] and r['errors'] == [], r['attempts']

        path, err, blocked = Y.section(url, 20, 25, 480, TMP / 'refused_a.mp4', 60, cfg)
        assert path is None and blocked and err == refusal, err
        did = Y.last_call()
        assert did['attempts'] == ['direct: bot_check', 'direct web_embedded: client_error'] and did['blocked'], did
        assert did['errors'] == [{'attempt': 'direct', 'answer': 'bot_check', 'said': refusal},
                                 {'attempt': 'direct web_embedded', 'answer': 'client_error', 'said': crash}], did['errors']
        r, blocked = Y.call(url, meta, 30, cfg)                # the cooldown: nothing is asked, and that is said too
        assert blocked and r['attempts'] == ['direct: skipped (cooldown)'] and r['errors'] == [], r

        block.unlink()
        y, _timing = D.youtube_probe(cfg)                      # doctor.py full shows who was asked and what each said
        assert y['metadata'] and y['section'] is False and y['section_blocked'] and y['section_detail'] == refusal, y
        assert y['section_attempts'] == ['direct: bot_check', 'direct web_embedded: client_error'], y
        assert [e['said'] for e in y['section_errors']] == [refusal, crash], y['section_errors']
        assert 'no download does' in D.youtube_problem(y) and '429' in D.youtube_problem(y)

        os.environ['SMF_FAKE_DL_OK_ROUTE'] = 'm3u8'            # doctor.py video: only the HLS formats download
        rep = D.video_debug(cfg, url, 5.0, 10.0)
        assert not rep['ok'] and all(not s['ok'] and s['blocked'] and s['error'] == refusal for s in rep['sections']), rep['sections']
        assert rep['sections'][0]['attempts'] == ['direct: bot_check', 'direct web_embedded: client_error'], rep['sections'][0]
        ways = {w['way']: w for w in rep['routes']}
        assert [w['ok'] for w in rep['routes']] == [False, True, False], rep['routes']
        https = ways['section, https formats']
        assert https['error'] == refusal and https['answer'] == 'bot_check' and https['said'] == [refusal], https
        assert ways['section, hls formats']['bytes'] == 20000 and 'error' not in ways['section, hls formats']
        assert not block.exists(), 'a look at the machine leaves no cooldown behind'
    finally:
        glob['tools'].update(keep_tools)
        glob['ytdlp']['pace_s'] = keep_pace
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        remembered.unlink(missing_ok=True)
        block.unlink(missing_ok=True)


def test_rate_limit_named_only_by_a_warning():
    """When YouTube answers a page with HTTP 429, yt-dlp only warns and goes on; what breaks after it is the rate
    limit's doing. The warning is read, the attempt counts as a refusal and the report quotes the 429, not the crash
    that followed. A warning about a bot check next to an error about the video is no refusal.
    (A Muse machine, 2026-12-02: `bot_check` stood next to KeyError('INNERTUBE_CONTEXT') in the report.)"""
    import copy
    import doctor as D
    from smflib import ytdlp as Y
    warn = 'WARNING: [youtube] x: Unable to download webpage: HTTP Error 429: Too Many Requests (caused by <HTTPError 429: Too Many Requests>)'
    crash = ("ERROR: [youtube] x: An extractor error has occurred. (caused by KeyError('INNERTUBE_CONTEXT')); please report "
             'this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template.')
    both = warn + "\nWARNING: [youtube] ('Unable to connect to proxy', RemoteDisconnected('x')). Retrying (1/3)...\n" + crash
    assert Y.is_block(both) and Y.block_line(both) == warn
    assert Y.is_client_error(crash) and not Y.is_block(crash)
    private = "WARNING: [youtube] x: Sign in to confirm you're not a bot.\nERROR: [youtube] x: Private video. Sign in if you've been granted access"
    assert not Y.is_block(private) and not Y.is_client_error(private), 'a warning about the bot check is no answer'
    nsig = 'WARNING: [youtube] x: nsig extraction failed; please report this issue on  https://github.com/…\nERROR: [youtube] x: Video unavailable'
    assert not Y.is_client_error(nsig) and not Y.is_block(nsig)
    assert Y.is_block('[https @ 0x55] HTTP error 429 Too Many Requests'), 'ffmpeg says it in its own words'
    assert Y.err_text({'err': both, 'said': warn}) == warn and Y.err_text({'err': both}).startswith('ERROR: [youtube] x: An extractor error')

    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    assert '--no-warnings' not in Y.cli(cfg, []), 'yt-dlp is always heard out'
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    remembered, block = C.state_dir() / 'yt_client.json', C.state_dir() / 'yt_block.json'
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_BROKEN_WHY', 'SMF_FAKE_DL_REFUSED', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_CLIENT='nobody', SMF_FAKE_BROKEN='web_embedded',
                      SMF_FAKE_BROKEN_WHY='429')
    try:
        remembered.unlink(missing_ok=True)
        block.unlink(missing_ok=True)
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] != 0 and blocked and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check'], r['attempts']
        said = [e['said'] for e in r['errors']]
        assert said[0].startswith("ERROR: [youtube] x: Sign in to confirm you're not a bot") and said[1] == warn, said
        assert Y.err_text(r) == warn and Y.block_why() == 'ip'
        # what stopped the watch page is kept with the step that said it
        assert 'page' not in r['errors'][0] and r['errors'][1]['page'] == ['http_429'], r['errors']

        Y.note_client('web_embedded')                        # asked first and alone refused: the next client is still asked
        block.unlink()
        os.environ.pop('SMF_FAKE_CLIENT')
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct web_embedded: bot_check', 'direct: ok'] and Y.client_now() is None, r['attempts']

        os.environ['SMF_FAKE_CLIENT'] = 'nobody'             # doctor.py video on the refused machine says so in words
        rep = D.video_debug(cfg, url, 5.0, 10.0)
        assert rep['blocked'] and not rep['ok'] and 'refuses this machine' in rep['problem'] and rep['detail'] == warn, rep
        assert rep['warnings'][0] == warn and not block.exists()
        why = D.youtube_problem({'metadata': False, 'blocked': True, 'detail': warn, 'attempts': rep['attempts']})
        assert 'refuses this IP' in why and 'HTTP Error 429' in why, why
    finally:
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        remembered.unlink(missing_ok=True)
        block.unlink(missing_ok=True)


def test_account_cookies_in_turn():
    """Account cookies from <state>/youtube_cookies/ are asked only after YouTube refused the machine without a login,
    in turn, each as a private copy. A cookie that proves broken is renamed -error and the next one asked; the bot
    check while a cookie is used rests that cookie and spends no other account. Outputs name a cookie by its place."""
    try:
        from PIL import Image  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import copy
    import shutil as sh
    import doctor as D
    from smflib import ytcookies as YC, ytdlp as Y
    fakes = ROOT / 'tests' / 'fakes'
    glob = C.config()
    keep_tools = {k: list(glob['tools'][k]) for k in ('ffmpeg', 'ffprobe')}
    glob['tools'].update(ffmpeg=[sys.executable, str(fakes / 'fake_ff.py'), 'ffmpeg'],
                         ffprobe=[sys.executable, str(fakes / 'fake_ff.py'), 'ffprobe'])
    cfg = copy.deepcopy(glob)
    cfg['tools']['ytdlp'] = [sys.executable, str(fakes / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    st = C.state_dir()
    pool, log = st / 'youtube_cookies', TMP / 'fake_cookie.log'
    state_files = [st / n for n in ('yt_client.json', 'yt_block.json', 'yt_cookies.json', 'cookies.txt', 'cookies.txt-error')]
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_NEEDS_LOGIN', 'SMF_FAKE_DL_REFUSED', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))
    secret = 'AFmmF2swRQSECRETVALUE'
    in_300_days = int(time.time() + 86400 * 300)

    def jar(word='', exp=None):
        exp = int(exp or in_300_days)
        return ('# Netscape HTTP Cookie File\n'
                f'.youtube.com\tTRUE\t/\tTRUE\t{exp}\tLOGIN_INFO\t{secret}{word}\n'
                f'#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t{exp}\t__Secure-3PAPISID\tabc/def\n'
                f'.google.com\tTRUE\t/\tTRUE\t{exp}\tNID\t511=xyz\n')

    def calls():
        return [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []

    def with_cookies():
        return [c for c in calls() if '--cookies' in c]

    try:
        for f in state_files:
            f.unlink(missing_ok=True)
        sh.rmtree(pool, ignore_errors=True)
        pool.mkdir()
        (pool / 'a.txt').write_text(jar(), encoding='utf-8')
        (pool / 'b.txt').write_text(jar(), encoding='utf-8')
        (pool / 'b.txt:Zone.Identifier.txt').write_text('x', encoding='utf-8') if os.name != 'nt' else None
        assert YC.login_problem(pool / 'a.txt') is None
        (TMP / 'ck_bad.txt').write_text('hello there', encoding='utf-8')
        assert YC.login_problem(TMP / 'ck_bad.txt') == 'not a Netscape cookie file'
        (TMP / 'ck_bad.txt').write_text(jar().replace('LOGIN_INFO', 'PREF'), encoding='utf-8')
        assert YC.login_problem(TMP / 'ck_bad.txt').startswith('no YouTube login')
        (TMP / 'ck_bad.txt').write_text(jar(exp=time.time() - 60), encoding='utf-8')
        assert YC.login_problem(TMP / 'ck_bad.txt') == 'LOGIN_INFO expired'
        assert YC.state_word(cfg) == '2 usable' and D.broken_clients(['direct cookie 2: client_error', 'direct tv: client_error']) == ['tv']

        # a machine YouTube answers: no call carries a login
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct: ok'] and not with_cookies(), r['attempts']

        # refused without a login: every client first, then the first cookie. It is a private copy: the file stays as it was
        os.environ['SMF_FAKE_NEEDS_LOGIN'] = '1'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and not blocked, r
        assert r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: ok'], r['attempts']
        last = with_cookies()[-1]
        login_arg = next(a for a in last if a.startswith('youtube:'))
        assert login_arg.startswith('youtube:player_client=default,-web_embedded;player_skip=webpage;player_js_version='), (
            "with a login: yt-dlp's own clients without web_embedded, the watch page left out, the player named: " + login_arg)
        assert pathlib.Path(last[last.index('--cookies') + 1]).parent.name == 'yt_cookies_tmp' and not list(C.cache_dir('yt_cookies_tmp').glob('*'))
        assert (pool / 'a.txt').read_text(encoding='utf-8') == jar() and not (st / 'yt_block.json').exists()
        assert YC.preferred() and Y.client_now() is None

        # cookies are asked first for a while, in turn
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct cookie 2: ok'], r['attempts']

        # A Muse machine, 2026-12-02: web_embedded breaks there (its embed page cannot be fetched). With a login yt-dlp
        # adds that client by itself and the whole call broke with it; the call with a login now leaves it out.
        os.environ['SMF_FAKE_BROKEN'] = 'web_embedded'
        YC.forget()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: client_error', 'direct cookie 1: ok'], r['attempts']
        old = copy.deepcopy(cfg)
        old['ytdlp']['cookies'] = {'player_client': ''}             # yt-dlp's own choice, as before: the call breaks
        YC.forget()
        r, blocked = Y.call(url, meta, 30, old)
        assert blocked and r['attempts'] == ['direct: bot_check', 'direct web_embedded: client_error', 'direct cookie 2: client_error'], r['attempts']
        assert not any('player_client' in a for a in with_cookies()[-1])
        os.environ.pop('SMF_FAKE_BROKEN')
        (st / 'yt_block.json').unlink()
        (st / 'yt_cookies.json').unlink()                           # back to where the test stood: cookie 1 is next, cookies first
        YC.pick(cfg)
        YC.pick(cfg)
        YC.note_works(cfg)

        # yt-dlp says a cookie is no longer valid: the file is renamed -error, the reason logged, the next cookie asked
        (pool / 'a.txt').write_text(jar('INVALIDLOGIN'), encoding='utf-8')
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct cookie 1: cookie_invalid', 'direct cookie 1: ok'], r['attempts']
        assert not (pool / 'a.txt').exists() and (pool / 'a.txt-error').exists()
        logged = (pool / '_errors.log').read_text(encoding='utf-8')
        assert 'a.txt\tthe account cookies are no longer valid' in logged and secret not in logged, logged
        assert secret not in json.dumps(r['errors']) and 'a.txt' not in json.dumps([r['attempts'], r['errors']])

        # the bot check while a cookie is used: the IP's doing. The cookie rests, it is not renamed, and that is a block
        (pool / 'b.txt').write_text(jar('BOTCHECKED'), encoding='utf-8')
        (pool / 'c.txt').write_text(jar(), encoding='utf-8')        # another account: not spent on this call
        before = len(with_cookies())
        r, blocked = Y.call(url, meta, 30, cfg)
        assert blocked and r['attempts'] == ['direct cookie 1: bot_check', 'direct: bot_check', 'direct web_embedded: bot_check'], r['attempts']
        assert len(with_cookies()) == before + 1 and (pool / 'b.txt').exists() and not YC.preferred()
        assert YC.summary(cfg) == {'enabled': True, 'files': 2, 'usable': 1, 'resting': 1, 'retired': 1, 'asked_first': False}
        assert YC.state_word(cfg) == '1 usable, 1 resting, 1 retired'

        # after the cooldown the clients come first again, then the cookie that does not rest
        (st / 'yt_block.json').unlink()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 2: ok'], r['attempts']

        # a file that is no cookie file is put aside before yt-dlp ever sees it
        (pool / 'c.txt').write_text('not a cookie file', encoding='utf-8')
        before = len(with_cookies())
        r, blocked = Y.call(url, meta, 30, cfg)
        assert blocked and (pool / 'c.txt-error').exists() and len(with_cookies()) == before, r['attempts']
        assert r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check'], r['attempts']
        (st / 'yt_block.json').unlink()

        # with a login YouTube offers nothing this machine can take: not the cookie's fault, the file stays.
        # (cookies were still asked first here; after this they are not)
        (pool / 'd.txt').write_text(jar('NOFORMATS'), encoding='utf-8')
        assert YC.preferred()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert blocked and (pool / 'd.txt').exists() and not YC.preferred(), r['attempts']
        assert r['attempts'] == ['direct cookie 2: no_formats', 'direct: bot_check', 'direct web_embedded: bot_check'], r['attempts']
        assert Y.err_text(r).startswith("ERROR: [youtube] x: Sign in to confirm you're not a bot"), 'the refusal is what is reported'
        (st / 'yt_block.json').unlink()

        # an answer about the video ends the asking before any cookie is touched
        os.environ.pop('SMF_FAKE_NEEDS_LOGIN')
        Y.note_client('web_embedded')
        before = len(with_cookies())
        r, blocked = Y.call('https://www.youtube.com/watch?v=NOEMBED0001', meta, 30, cfg)
        assert r['attempts'] == ['direct web_embedded: error'] and len(with_cookies()) == before, r['attempts']
        (st / 'yt_client.json').unlink()

        # the single <state>/cookies.txt of older installs is one more cookie; doctor counts and never names
        sh.rmtree(pool)
        (st / 'yt_cookies.json').unlink(missing_ok=True)
        (st / 'cookies.txt').write_text(jar(), encoding='utf-8')
        os.environ['SMF_FAKE_NEEDS_LOGIN'] = '1'
        y, _timing = D.youtube_probe(cfg)
        assert y['metadata'] and y['attempts'][-1] == 'direct cookie 1: ok' and y['section'], y
        assert y['cookies'] == {'enabled': True, 'files': 1, 'usable': 1, 'resting': 0, 'retired': 0, 'asked_first': True}, y['cookies']
        cfg['ytdlp']['cookies'] = {'enabled': False}                # switched off: as if there were none
        (st / 'yt_cookies.json').unlink()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert blocked and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check'] and YC.state_word(cfg) == 'off'
    finally:
        glob['tools'].update(keep_tools)
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        sh.rmtree(pool, ignore_errors=True)
        for f in state_files:
            f.unlink(missing_ok=True)


def test_reload_page_stale_memory_and_small_client():
    """Three things a Muse machine showed on 2026-12-02. "The page needs to be reloaded" stops the route like a refusal
    but is named reload_page: the cookie used does not rest, it is asked once more with the player script named, and
    what yt-dlp warned about its other clients is kept. A remembered client that the bot check refuses is no longer
    asked first. doctor passes over a client that only offers pictures too small to read."""
    try:
        from PIL import Image  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import copy
    import shutil as sh
    import doctor as D
    from smflib import ytcookies as YC, ytdlp as Y
    fakes = ROOT / 'tests' / 'fakes'
    glob = C.config()
    keep_tools = {k: list(glob['tools'][k]) for k in ('ffmpeg', 'ffprobe')}
    glob['tools'].update(ffmpeg=[sys.executable, str(fakes / 'fake_ff.py'), 'ffmpeg'],
                         ffprobe=[sys.executable, str(fakes / 'fake_ff.py'), 'ffprobe'])
    cfg = copy.deepcopy(glob)
    cfg['tools']['ytdlp'] = [sys.executable, str(fakes / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    st = C.state_dir()
    pool = st / 'youtube_cookies'
    state_files = [st / n for n in ('yt_client.json', 'yt_block.json', 'yt_cookies.json')]
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_NEEDS_LOGIN', 'SMF_FAKE_SMALL_CLIENT', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ['SMF_FAKE_BASE'] = 'http://127.0.0.1:9'
    reload_page = 'ERROR: [youtube] x: The page needs to be reloaded.'
    exp = int(time.time() + 86400 * 300)
    real_others = D.other_clients
    try:
        for f in state_files:
            f.unlink(missing_ok=True)
        sh.rmtree(pool, ignore_errors=True)
        assert Y.is_block(reload_page) and Y.block_line(reload_page) == reload_page

        # with a login the player is named from the first try; YouTube cannot be asked for a newer one here, so
        # there is no second try. No other account is asked, the cookie does not rest, and the warning about the
        # other client is kept
        pool.mkdir()
        for name in ('a.txt', 'b.txt'):
            (pool / name).write_text('# Netscape HTTP Cookie File\n'
                                     f'.youtube.com\tTRUE\t/\tTRUE\t{exp}\tLOGIN_INFO\tRELOADPAGE\n'
                                     f'.youtube.com\tTRUE\t/\tTRUE\t{exp}\t__Secure-3PAPISID\tx\n', encoding='utf-8')
        os.environ['SMF_FAKE_NEEDS_LOGIN'] = '1'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert blocked and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: reload_page'], r['attempts']
        last = r['errors'][-1]
        assert last['said'] == reload_page and last['warnings'] == ['WARNING: [youtube] x: tv_samsung client: sign in to confirm'], last
        assert 'warnings' not in r['errors'][0] and YC.summary(cfg)['resting'] == 0 and Y.err_text(r) == reload_page
        assert Y.player_trouble(reload_page) == 'reload_page' and Y.player_trouble('WARNING: ' + reload_page) is None
        sh.rmtree(pool)
        for f in state_files:
            f.unlink(missing_ok=True)
        os.environ.pop('SMF_FAKE_NEEDS_LOGIN')

        # a client is remembered because it was answered once; the bot check refuses it now: it is not asked first again
        Y.note_client('tv_simply')
        os.environ['SMF_FAKE_CLIENT'] = 'nobody'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert blocked and r['attempts'] == ['direct tv_simply: bot_check', 'direct: bot_check', 'direct web_embedded: bot_check'], r['attempts']
        assert Y.client_now() is None and Y.client_order(cfg) == [None, 'web_embedded']
        (st / 'yt_block.json').unlink()

        # doctor: tv_simply is answered, but with 360p only; the next client that offers readable pictures is taken
        D.other_clients = lambda skip=(): ['android_vr', 'tv_simply', 'tv']
        os.environ.update(SMF_FAKE_CLIENT='tv_simply,tv', SMF_FAKE_SMALL_CLIENT='tv_simply')
        rows = D.client_ladder(cfg, url, 480)
        assert [(c['client'], c['ok'], c.get('too_small')) for c in rows] == [('android_vr', False, None), ('tv_simply', True, True),
                                                                             ('tv', True, None)], rows
        assert rows[1]['max_height'] == 360 and rows[2]['max_height'] == 1080
        y, _timing = D.youtube_probe(cfg)
        assert y['metadata'] and y['learned_client'] == 'tv' and Y.client_now() == 'tv', y
        os.environ['SMF_FAKE_CLIENT'] = 'tv_simply'          # only the small one is answered: nothing is learned
        for f in state_files:
            f.unlink(missing_ok=True)
        y, _timing = D.youtube_probe(cfg)
        assert not y['metadata'] and y['blocked'] and 'learned_client' not in y and Y.client_now() is None, y
        assert [c.get('too_small') for c in y['other_clients']] == [None, True, None]
    finally:
        D.other_clients = real_others
        glob['tools'].update(keep_tools)
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        sh.rmtree(pool, ignore_errors=True)
        for f in state_files:
            f.unlink(missing_ok=True)


def test_proxies_probed_rested_and_taken_in_turn():
    """Proxies of <state>/proxies.txt are a route only after YouTube refused the machine's own address. Each is probed
    before use (its handshake and its CONNECT to YouTube, nothing more); one that fails, lets a call down or is refused
    too rests, and the next is asked. A machine that only gets out through a proxy of its own is told so. No address,
    name or password of a proxy reaches an output or the state file. (A fake SOCKS5 proxy and a fake machine proxy.)"""
    import copy
    import select
    import shutil as sh
    import socket
    import socketserver
    import threading
    from smflib import ytcookies as YC, ytdlp as Y, ytproxy as YP
    asked_for, machine = [], {'mode': 'allow', 'target': None}

    def read(s, n):
        buf = b''
        while len(buf) < n:
            chunk = s.recv(n - len(buf))
            if not chunk:
                raise OSError('closed')
            buf += chunk
        return buf

    class Socks(socketserver.BaseRequestHandler):            # a SOCKS5 proxy that wants user / secretpw
        def handle(self):
            s = self.request
            try:
                methods = read(s, read(s, 2)[1])
                if 2 not in methods:
                    return s.sendall(b'\x05\xff')
                s.sendall(b'\x05\x02')
                user = read(s, read(s, 2)[1])
                password = read(s, read(s, 1)[0])
                if (user, password) != (b'user', b'secretpw'):
                    return s.sendall(b'\x01\x01')
                s.sendall(b'\x01\x00')
                read(s, 4)
                host = read(s, read(s, 1)[0])
                read(s, 2)
                asked_for.append(host.decode())
                s.sendall(b'\x05\x00\x00\x01' + b'\x00' * 6)
            except OSError:
                pass

    class Machine(socketserver.BaseRequestHandler):          # the machine's own HTTP proxy: CONNECT, then bytes both ways
        def handle(self):
            s = self.request
            head = b''
            while b'\r\n\r\n' not in head:
                chunk = s.recv(1)
                if not chunk:
                    return
                head += chunk
            if machine['mode'] != 'allow':
                return s.sendall(b'HTTP/1.1 403 Forbidden\r\n\r\n')
            up = socket.create_connection(machine['target'], timeout=5)
            s.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
            try:
                while True:
                    ready, _w, _x = select.select([s, up], [], [], 5)
                    if not ready:
                        break
                    for a, b in ((s, up), (up, s)):
                        if a in ready:
                            data = a.recv(4096)
                            if not data:
                                return
                            b.sendall(data)
            except OSError:
                pass
            finally:
                up.close()

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    class Gate(socketserver.BaseRequestHandler):             # a network that takes every connection itself and answers
        def handle(self):                                    # in the proxy's place, as the sandbox of a Muse machine does
            try:
                self.request.recv(64)
                self.request.sendall(b'HTTP/1.1 400 Bad Request\r\n\r\n')
            except OSError:
                pass

    socks, mach, gate = Server(('127.0.0.1', 0), Socks), Server(('127.0.0.1', 0), Machine), Server(('127.0.0.1', 0), Gate)
    for srv in (socks, mach, gate):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    sport = socks.server_address[1]
    machine['target'] = ('127.0.0.1', sport)
    good, dead = f'socks5h://user:secretpw@127.0.0.1:{sport}', 'socks5h://user:secretpw@127.0.0.1:9'
    # An address no connection reaches: a port nothing listens on, found by taking one and giving it back. Not a name
    # that "does not exist": on a Muse machine every name resolves and every connection is accepted by its own gate.
    hole = socket.socket()
    hole.bind(('127.0.0.1', 0))
    outside = f'socks5h://user:secretpw@127.0.0.1:{hole.getsockname()[1]}'
    hole.close()
    walled = f'socks5h://user:secretpw@127.0.0.1:{gate.server_address[1]}'
    st = C.state_dir()
    files = [st / n for n in ('proxies.txt', 'yt_proxies.json', 'yt_block.json', 'yt_client.json', 'yt_cookies.json')]
    pool, log = st / 'youtube_cookies', TMP / 'fake_proxy.log'
    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    cfg['ytdlp']['proxy'] = {'check_timeout_s': 3}
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_NEEDS_LOGIN', 'SMF_FAKE_PROXY', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG',
             'HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))

    def calls():
        return [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []

    def fresh(text=None):
        for f in files:
            f.unlink(missing_ok=True)
        if text is not None:
            (st / 'proxies.txt').write_text(text, encoding='utf-8')

    try:
        sh.rmtree(pool, ignore_errors=True)
        fresh(f'# my proxies\n\nuser:secretpw@127.0.0.1:{sport}\nhttp://u:p@10.0.0.1:3128\n')
        assert YP.lines() == [good, 'http://u:p@10.0.0.1:3128'] and Y.proxies() == YP.lines()
        # the layouts proxy sellers hand out: host:port:user:pass and user:pass:host:port, with or without a scheme
        assert YP.normal('socks5://10.1.2.3:23456:user:secretpw') == 'socks5h://user:secretpw@10.1.2.3:23456'
        assert YP.normal('10.1.2.3:23456:user:p@ss/w') == 'socks5h://user:p%40ss%2Fw@10.1.2.3:23456'
        assert YP.normal('http://user:secretpw:10.1.2.3:8080') == 'http://user:secretpw@10.1.2.3:8080'
        assert YP.parse(YP.normal('10.1.2.3:23456:user:p@ss/w')) == ('socks', 'user', 'p@ss/w', '10.1.2.3', 23456)
        assert YP.parse(good) == ('socks', 'user', 'secretpw', '127.0.0.1', sport) and YP.parse('http://u:p@h')[0] == 'http'

        # the probe: the proxy's handshake and its CONNECT to YouTube; a wrong password and a dead proxy are told apart
        assert YP.reach(good, cfg) == {'ok': True, 'stage': None, 'error': None} and asked_for == ['www.youtube.com']
        bad = YP.reach(good.replace('secretpw', 'wrong'), cfg)
        assert not bad['ok'] and bad['stage'] == 'auth', bad
        gone = YP.reach(dead, cfg)
        assert not gone['ok'] and gone['stage'] == 'tcp' and 'secretpw' not in json.dumps(gone), gone

        # a network gate answers in the proxy's place: that is not a refused password, and not a proxy either
        at_gate = YP.reach(walled, cfg)
        assert not at_gate['ok'] and at_gate['stage'] == 'not_socks' and 'not the proxy' in at_gate['error'], at_gate

        # a machine that only gets out through a proxy of its own: no connection to the outside proxy, a tunnel would do
        assert YP.reach(outside, cfg)['stage'] == 'tcp'
        os.environ['HTTPS_PROXY'] = f'http://127.0.0.1:{mach.server_address[1]}'
        assert YP.machine_proxy() == ('127.0.0.1', mach.server_address[1], None)
        assert YP.reach(outside, cfg, through_machine_proxy=True)['ok']
        fresh(f'{outside}\n{good}\n')
        rep = YP.probe(cfg)
        assert rep['how'] == 'direct' and (rep['lines'], rep['probed'], rep['direct'], rep['through_machine_proxy']) == (2, 2, 1, 1), rep
        assert rep['rows'][0]['direct'].startswith('tcp: ') and rep['rows'][0]['through_machine_proxy'] == 'ok' and rep['rows'][1]['direct'] == 'ok'
        fresh(f'{outside}\n')
        assert YP.probe(cfg)['how'] == 'only_through_machine_proxy'
        fresh(f'{walled}\n')                                  # the Muse sandbox: its gate takes the direct connection
        rep = YP.probe(cfg)
        assert rep['how'] == 'only_through_machine_proxy' and rep['rows'][0]['direct'].startswith('not_socks: '), rep
        assert rep['rows'][0]['through_machine_proxy'] == 'ok' and YP.summary(cfg)['resting'] == 1, rep
        fresh(f'{outside}\n')
        machine['mode'] = 'deny'
        rep = YP.probe(cfg)
        assert rep['how'] == 'unreachable' and '403' in rep['rows'][0]['through_machine_proxy'], rep
        told = json.dumps(rep) + (st / 'yt_proxies.json').read_text(encoding='utf-8')
        assert not any(w in told for w in ('secretpw', '127.0.0.1')), 'no address, no password'
        os.environ.pop('HTTPS_PROXY')

        # a machine YouTube answers: no proxy is probed or used
        fresh(f'{dead}\n{good}\n')
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct: ok'] and not (st / 'yt_proxies.json').exists()

        # refused on its own address: the dead proxy fails its probe and rests, the next one carries the call
        os.environ.update(SMF_FAKE_CLIENT='nobody', SMF_FAKE_PROXY='ok')
        r, blocked = Y.call(url, meta, 40, cfg)
        assert r['rc'] == 0 and not blocked, r
        assert r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'proxy 2: ok'], r['attempts']
        through = [c for c in calls() if '--proxy' in c]
        assert len(through) == 1 and through[0][through[0].index('--proxy') + 1] == good
        assert 'secretpw' not in json.dumps([r['attempts'], r['errors']]) and YP.summary(cfg) == {'lines': 2, 'usable': 1, 'resting': 1}
        assert YP.state_word(cfg) == '1 usable, 1 resting'
        r, blocked = Y.call(url, meta, 40, cfg)                # the cooldown of the own address: straight to the proxy
        assert r['rc'] == 0 and r['attempts'] == ['direct: skipped (cooldown)', 'proxy 2: ok'], r['attempts']

        # YouTube refuses the proxy's address too: that proxy rests, and with none left it is a block
        os.environ['SMF_FAKE_PROXY'] = 'refused'
        r, blocked = Y.call(url, meta, 40, cfg)
        assert blocked and r['attempts'] == ['direct: skipped (cooldown)', 'proxy 2: bot_check', 'proxy 2 web_embedded: bot_check'], r['attempts']
        assert YP.summary(cfg)['usable'] == 0
        r, blocked = Y.call(url, meta, 40, cfg)
        assert blocked and r['attempts'] == ['direct: skipped (cooldown)'] and 'no proxy of <state>/proxies.txt can be used' in r['err'], r

        # the proxy lets the call down: no word about YouTube or the video; it rests and the call stays refused
        fresh(f'{good}\n')
        Y.note_block(cfg)
        os.environ['SMF_FAKE_PROXY'] = 'conn'
        r, blocked = Y.call(url, meta, 40, cfg)
        assert blocked and r['attempts'] == ['direct: skipped (cooldown)', 'proxy 1: proxy_error'] and YP.summary(cfg)['resting'] == 1, r

        # an account's cookie stays on the machine's own address: the call through a proxy carries no login
        fresh(f'{good}\n')
        pool.mkdir()
        exp = int(time.time() + 86400 * 300)
        (pool / 'a.txt').write_text(f'# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t{exp}\tLOGIN_INFO\tBOTCHECKED\n'
                                    f'.youtube.com\tTRUE\t/\tTRUE\t{exp}\t__Secure-3PAPISID\tx\n', encoding='utf-8')
        os.environ.update(SMF_FAKE_NEEDS_LOGIN='1', SMF_FAKE_PROXY='ok')
        r, blocked = Y.call(url, meta, 40, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: bot_check',
                                                  'proxy 1: ok'], r['attempts']
        assert '--cookies' not in [c for c in calls() if '--proxy' in c][-1] and YC.summary(cfg)['resting'] == 1
    finally:
        for srv in (socks, mach, gate):
            srv.shutdown()
            srv.server_close()
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        sh.rmtree(pool, ignore_errors=True)
        for f in files:
            f.unlink(missing_ok=True)


def test_login_call_leaves_out_a_watch_page_that_cannot_be_fetched():
    """On a Muse machine the watch page could not be fetched (its own proxy dropped it). A call without a login needs
    that page; a call with a login does not: once the page was seen to fail, the cookie step no longer asks for it.
    The page is asked for again when a call without a login is answered. Retry lines are kept out of `warnings`.
    This is the machine that sends yt-dlp's own headers (ytdlp.headers: ytdlp); with plain headers a call with a
    login never asks for the page (test_calls_without_a_login_carry_plain_headers)."""
    import copy
    import shutil as sh
    from smflib import ytcookies as YC, ytdlp as Y
    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'], headers='ytdlp')
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    st = C.state_dir()
    pool, log = st / 'youtube_cookies', TMP / 'fake_page.log'
    state_files = [st / n for n in ('yt_client.json', 'yt_block.json', 'yt_cookies.json', 'yt_page.json')]
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_NEEDS_LOGIN', 'SMF_FAKE_PAGE', 'SMF_FAKE_PROXY', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))
    exp = int(time.time() + 86400 * 300)

    def yt_arg(call):
        return next((a for a in call if a.startswith('youtube:')), None)

    def calls():
        return [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []

    try:
        for f in state_files:
            f.unlink(missing_ok=True)
        sh.rmtree(pool, ignore_errors=True)
        pool.mkdir()
        (pool / 'a.txt').write_text(f'# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t{exp}\tLOGIN_INFO\tx\n'
                                    f'.youtube.com\tTRUE\t/\tTRUE\t{exp}\t__Secure-3PAPISID\tx\n', encoding='utf-8')
        assert Y.youtube_args() == [] and Y.youtube_args(None, True) == ['--extractor-args', 'youtube:player_skip=webpage']
        assert Y.youtube_args('tv', True) == ['--extractor-args', 'youtube:player_client=tv;player_skip=webpage']
        made = Y.cli(cfg, [])
        assert made[made.index('--extractor-retries') + 1] == '1'

        # the page cannot be fetched: the calls without a login say so and are refused; the call with a login leaves it out
        os.environ.update(SMF_FAKE_PAGE='dropped', SMF_FAKE_NEEDS_LOGIN='1')
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: ok'], r['attempts']
        seen = calls()
        # once the page was seen to fail, yt-dlp is also told which player script to use: it has no page to learn it from
        pin = ';player_js_version=' + cfg['ytdlp']['player']['pin']
        assert [yt_arg(c) for c in seen] == [None, 'youtube:player_client=web_embedded' + pin,
                                             'youtube:player_client=default,-web_embedded;player_skip=webpage' + pin], [yt_arg(c) for c in seen]
        page_warning = ("WARNING: [youtube] x: Unable to download webpage: ('Unable to connect to proxy', "
                        "RemoteDisconnected('Remote end closed connection without response'))")
        assert r['errors'][0]['warnings'] == [page_warning], r['errors'][0]
        assert r['errors'][0]['page'] == ['connection_closed'] and r['errors'][1]['page'] == ['connection_closed'], r['errors']
        assert Y.page_fails_now()

        # remembered: with cookies asked first, the next call does not ask for the page either
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct cookie 1: ok'] and yt_arg(calls()[-1]).endswith(';player_skip=webpage' + pin), r['attempts']

        # while the page cannot be fetched the step with a login comes first even when no cookie was answered lately:
        # a call without a login is refused then. doctor does not try five more clients without a login either
        YC.forget()
        before = len(calls())
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct cookie 1: ok'] and len(calls()) == before + 1, r['attempts']
        import doctor as D
        (pool / 'a.txt').write_text((pool / 'a.txt').read_text(encoding='utf-8').replace('LOGIN_INFO\tx', 'LOGIN_INFO\tBOTCHECKED'), encoding='utf-8')
        y, _timing = D.youtube_probe(cfg)
        assert not y['metadata'] and y['blocked'] and 'other_clients' not in y and y['other_clients_not_tried'], y
        assert y['attempts'] == ['direct cookie 1: bot_check', 'direct: bot_check', 'direct web_embedded: bot_check'], y['attempts']
        # its note says what yt-dlp said about the page, and nothing about a page asked on its own that was not asked
        note = D.watch_page_reading(y, None)
        assert note.startswith('in the YouTube call yt-dlp did not get the watch page: the connection was closed before '
                               'the page came (youtube.errors[].warnings). While that lasts'), note
        (st / 'yt_block.json').unlink()
        (st / 'yt_cookies.json').unlink()
        (pool / 'a.txt').write_text((pool / 'a.txt').read_text(encoding='utf-8').replace('BOTCHECKED', 'x'), encoding='utf-8')
        YC.note_works(cfg)

        # after page_rest_s the calls without a login are asked first again; the page comes, and all is as before
        os.environ.pop('SMF_FAKE_PAGE')
        os.environ.pop('SMF_FAKE_NEEDS_LOGIN')
        YC.forget()
        C.write_json(st / 'yt_page.json', {'fails_until': time.time() - 1})
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct: ok'] and not Y.page_fails_now(), r['attempts']
        os.environ['SMF_FAKE_NEEDS_LOGIN'] = '1'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'][-1] == 'direct cookie 1: ok' and yt_arg(calls()[-1]) == 'youtube:player_client=default,-web_embedded', calls()[-1]
    finally:
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        sh.rmtree(pool, ignore_errors=True)
        for f in state_files:
            f.unlink(missing_ok=True)


def test_player_script_named_when_no_page_tells_it():
    """On a Muse machine yt-dlp could fetch no page that names YouTube's player script. A call with a login then broke
    ("expected string or bytes-like object, got 'NoneType'") or got "The page needs to be reloaded". The skill names
    the script up front (the pin of the config, or what the machine learned itself): at once while the watch page
    cannot be fetched, else in a second ask with the same cookie. A pin YouTube no longer accepts is replaced by what
    iframe_api and the script say; no cookie rests over it. doctor reports which pages the machine can fetch."""
    import copy
    import http.server
    import shutil as sh
    import threading
    import doctor as D
    from smflib import ytcookies as YC, ytdlp as Y, ytplayer as YPL
    old, new = '20000@aaaaaaaa', '21000@bbbbbbbb'
    script_path = '/s/player/bbbbbbbb/tv-player-ias.vflset/tv-player-ias.js'
    served = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split('?')[0]
            served.append(path)
            if path == '/iframe_api':                # slashes escaped, as YouTube sends them
                body = "var scriptUrl = 'https:\\/\\/www.youtube.com\\/s\\/player\\/BBBBBBBB\\/www-widgetapi.vflset\\/www-widgetapi.js';"
            elif path == script_path:
                body = 'var a={signatureTimestamp:21000,b:1};' + 'x' * 2000
            elif path == '/watch':
                body = '<html>watch</html>'
            else:
                self.send_error(404)
                return
            body = body.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    cfg['ytdlp']['player'] = dict(cfg['ytdlp']['player'], pin=old, pin_date='2026-12-01',
                                  base_url=f'http://127.0.0.1:{srv.server_address[1]}')
    cfg['doctor']['test_video_url'] = 'https://www.youtube.com/watch?v=GOODVIDEO01'
    offline = copy.deepcopy(cfg)                     # the same machine when YouTube's pages cannot be fetched
    offline['ytdlp']['player']['base_url'] = 'http://127.0.0.1:9'
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    st = C.state_dir()
    pool, log = st / 'youtube_cookies', TMP / 'fake_player.log'
    state_files = [st / n for n in ('yt_client.json', 'yt_block.json', 'yt_cookies.json', 'yt_page.json', 'yt_player.json')]
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_NEEDS_LOGIN', 'SMF_FAKE_PAGE', 'SMF_FAKE_NO_PLAYER', 'SMF_FAKE_PLAYER',
             'SMF_FAKE_PROXY', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))
    exp = int(time.time() + 86400 * 300)
    broke = "ERROR: expected string or bytes-like object, got 'NoneType'"

    def yt_arg(call):
        return next((a for a in call if a.startswith('youtube:')), None)

    def calls():
        return [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []

    def fresh(*keep_files):
        for f in state_files:
            if f.name not in keep_files:
                f.unlink(missing_ok=True)
        log.unlink(missing_ok=True)
        served.clear()

    try:
        fresh()
        sh.rmtree(pool, ignore_errors=True)
        pool.mkdir()
        for name in ('a.txt', 'b.txt'):
            (pool / name).write_text(f'# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t{exp}\tLOGIN_INFO\tx\n'
                                     f'.youtube.com\tTRUE\t/\tTRUE\t{exp}\t__Secure-3PAPISID\tx\n', encoding='utf-8')
        assert Y.youtube_args('tv', True, old) == ['--extractor-args', f'youtube:player_client=tv;player_skip=webpage;player_js_version={old}']
        assert Y.player_trouble(broke) == 'no_player' and Y.player_trouble('ERROR: [youtube] x: Video unavailable') is None
        assert YPL.current(cfg)['source'] == 'shipped' and YPL.pin(cfg) == old
        assert YPL.pin({'ytdlp': {'player': {'pin': 'nonsense'}}}) is None
        shipped = C.config()['ytdlp']['player']      # what the skill ships: a pin yt-dlp accepts, and its day
        assert YPL._PIN.fullmatch(shipped['pin']) and YPL._day(shipped['pin_date']) > 0, shipped

        # with yt-dlp's own headers a call with a login asks for the page. The page comes, yet yt-dlp does not learn
        # the player: the same cookie is asked once more with it named
        own = copy.deepcopy(cfg)
        own['ytdlp']['headers'] = 'ytdlp'
        os.environ.update(SMF_FAKE_NEEDS_LOGIN='1', SMF_FAKE_NO_PLAYER='1', SMF_FAKE_PLAYER=old)
        r, blocked = Y.call(url, meta, 30, own)
        assert r['rc'] == 0 and not blocked and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: no_player',
                                                                  'direct cookie 1, player named: ok'], r['attempts']
        seen = calls()
        assert yt_arg(seen[-2]) == 'youtube:player_client=default,-web_embedded', seen[-2]
        assert yt_arg(seen[-1]) == f'youtube:player_client=default,-web_embedded;player_js_version={old}', seen[-1]
        assert seen[-1][seen[-1].index('--cookies') + 1] == seen[-2][seen[-2].index('--cookies') + 1]       # no other account
        assert r['errors'][-1]['attempt'] == 'direct cookie 1' and r['errors'][-1]['answer'] == 'no_player' and r['errors'][-1]['said'] == broke
        assert served == [] and not (st / 'yt_player.json').exists()        # the pin was there: YouTube was not asked
        # with plain headers the call with a login names the player and leaves the page out from its first try
        fresh()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: ok'], r['attempts']
        assert yt_arg(calls()[-1]) == f'youtube:player_client=default,-web_embedded;player_skip=webpage;player_js_version={old}', calls()[-1]
        assert not Y.page_fails_now()

        # the watch page cannot be fetched: from then on every call on this address names the player at once
        fresh()
        os.environ['SMF_FAKE_PAGE'] = 'dropped'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: ok'], r['attempts']
        assert [yt_arg(c) for c in calls()] == [None, f'youtube:player_client=web_embedded;player_js_version={old}',
                                                f'youtube:player_client=default,-web_embedded;player_skip=webpage;player_js_version={old}']

        # YouTube no longer accepts the pin: which player is current is asked of YouTube, and the same cookie goes again
        fresh('yt_page.json')
        os.environ['SMF_FAKE_PLAYER'] = new
        r, blocked = Y.call(url, meta, 40, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct cookie 1: reload_page', 'direct cookie 1, player named: ok'], r['attempts']
        assert served == ['/iframe_api', script_path], served
        assert YPL.pin(cfg) == new and YPL.summary(cfg)['source'] == 'learned' and YC.summary(cfg)['resting'] == 0
        assert yt_arg(calls()[-1]).endswith(f';player_skip=webpage;player_js_version={new}'), calls()[-1]
        r, blocked = Y.call(url, meta, 30, cfg)      # the next call names the learned one from the start
        assert r['attempts'] == ['direct cookie 2: ok'] and yt_arg(calls()[-1]).endswith(new) and len(served) == 2, r['attempts']
        learned = C.read_json(st / 'yt_player.json')
        C.write_json(st / 'yt_player.json', dict(learned, at=1.0))          # a pin shipped later than the learned one wins
        assert YPL.current(cfg)['source'] == 'shipped'

        # the pin is refused and YouTube cannot be asked: no second ask, the cookie does not rest, and the next
        # call does not ask YouTube's pages again right away
        fresh('yt_page.json')
        r, blocked = Y.call(url, meta, 30, offline)
        assert blocked and r['attempts'] == ['direct cookie 1: reload_page', 'direct: bot_check', 'direct web_embedded: bot_check'], r['attempts']
        assert YC.summary(offline)['resting'] == 0 and served == [] and YPL.pin(offline) == old
        assert YPL.refresh(offline).get('skipped') and not YPL.refresh(offline, force=True)['ok']
        why = D.youtube_problem({'metadata': False, 'blocked': True, 'detail': 'x', 'attempts': r['attempts']})
        assert 'reload_page' in why and 'youtube_pages' in why, why
        why = D.youtube_problem({'metadata': False, 'blocked': False, 'detail': broke, 'attempts': ['direct cookie 1: no_player']})
        assert why.startswith("yt-dlp could not get YouTube's player script"), why

        # doctor: which pages can be fetched; what iframe_api and the script say becomes the machine's pin
        fresh()
        pg = D.youtube_pages(cfg)
        assert served[:3] == ['/watch', '/iframe_api', script_path], served
        assert pg['watch_page']['ok'] and pg['watch_page']['watch_page'] is False, pg       # answered, but not YouTube's page
        assert pg['iframe_api']['player'] == 'bbbbbbbb' and pg['player_script']['sts'] == '21000', pg
        assert pg['player_tries'] == 1 and pg['player'] == {'pin': new, 'source': 'learned', 'age_days': 0.0}, pg
        # plain HTTP got the page: it is then asked once the way yt-dlp asks it (where yt-dlp can be imported)
        through = pg['through_ytdlp']
        if through.get('ok'):
            # two requests: with yt-dlp's own headers, then with the plain two
            assert list(through['forms']) == ['as_ytdlp', 'plain_headers'] and all(f['ok'] for f in through['forms'].values()), through
            assert served[3:] == ['/watch'] * 2 and 'first_hop' not in through, served
        else:
            assert through['error'].startswith('yt-dlp cannot be used') and len(served) == 3, through
        # the call without a login came first, asked as a shot asks; it was answered, so what the machine remembered
        # from the time such calls failed is gone
        alone, asked = pg['without_login'], calls()[0]
        assert alone['answer'] == 'ok' and alone['headers'] == 'replaced' and alone['max_height'] == 1080 and alone['memory_cleared'], alone
        assert asked[asked.index('--add-headers') + 1] == 'User-Agent:' + C.UA and '--cookies' not in asked and yt_arg(asked) is None, asked
        assert asked[-3:] == ['-J', '--skip-download', f'http://127.0.0.1:{srv.server_address[1]}/watch?v=GOODVIDEO01'], asked
        assert not Y.page_fails_now() and not YC.preferred() and not (st / 'yt_block.json').exists()
        D.youtube_pages(cfg)                         # the script is fetched again although the player is known
        assert served.count(script_path) == 2
        pg = D.youtube_pages(offline)
        assert not pg['watch_page']['ok'] and pg['watch_page']['tries'] == 2 and pg['watch_page']['error'], pg
        assert not pg['iframe_api']['ok'] and pg['player_script'] == {'ok': None, 'skipped': 'iframe_api named no player'}, pg
        assert pg['player_tries'] == 2 and pg['player']['pin'] == new       # what was learned stays
        assert pg['through_ytdlp'] == {'skipped': 'plain HTTP does not get the watch page either'}, pg
        assert pg['without_login'] == pg['through_ytdlp'], pg
    finally:
        srv.shutdown()
        srv.server_close()
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        sh.rmtree(pool, ignore_errors=True)
        for f in state_files:
            f.unlink(missing_ok=True)


def test_calls_without_a_login_carry_plain_headers():
    """On a Muse machine the watch page came with two plain headers and not with yt-dlp's own, and a call without a
    login that carried the plain two was answered. Calls without a login carry them; a call with a login is left as
    it was. The step with a login stays the fallback, also for a download that fails without one.
    (The stand-in for yt-dlp is a program of its own, so the plain headers reach it as --add-headers.)"""
    import copy
    import shutil as sh
    from smflib import ytcookies as YC, ytdlp as Y
    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system', fallback_clients=['web_embedded'])
    own = copy.deepcopy(cfg)
    own['ytdlp']['headers'] = 'ytdlp'                # yt-dlp's own headers, as before
    url, meta = 'https://www.youtube.com/watch?v=GOODVIDEO01', ['-J', '--skip-download']
    st = C.state_dir()
    pool, log = st / 'youtube_cookies', TMP / 'fake_agent.log'
    state_files = [st / n for n in ('yt_client.json', 'yt_block.json', 'yt_cookies.json', 'yt_page.json')]
    names = ('SMF_FAKE_CLIENT', 'SMF_FAKE_BROKEN', 'SMF_FAKE_NEEDS_LOGIN', 'SMF_FAKE_PAGE', 'SMF_FAKE_PROXY', 'SMF_FAKE_DL_NEEDS_LOGIN',
             'SMF_FAKE_MAX_SECTION_H', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    for k in names:
        os.environ.pop(k, None)
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))
    exp = int(time.time() + 86400 * 300)
    out = TMP / 'agent_dl'

    def calls():
        return [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []

    def agent(call):
        return call[call.index('--add-headers') + 1] if '--add-headers' in call else None

    def fresh():
        for f in state_files:
            f.unlink(missing_ok=True)
        log.unlink(missing_ok=True)
        sh.rmtree(out, ignore_errors=True)
        out.mkdir()

    def download(height=480):
        return ['-f', f'bv*[height<={height}]', '--download-sections', '*20.00-25.00', '-o', str(out / 'x.%(ext)s')]

    try:
        fresh()
        sh.rmtree(pool, ignore_errors=True)
        pool.mkdir()
        (pool / 'a.txt').write_text(f'# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t{exp}\tLOGIN_INFO\tx\n'
                                    f'.youtube.com\tTRUE\t/\tTRUE\t{exp}\t__Secure-3PAPISID\tx\n', encoding='utf-8')

        def counted(before):
            """What Y.tally() gained since `before`."""
            now = Y.tally()
            return {k: now[k] - before.get(k, 0) for k in now if now[k] - before.get(k, 0)}

        # the page comes for the plain headers: the first call is answered, and no account is asked
        os.environ['SMF_FAKE_PAGE'] = 'agent'
        assert Y.headers_mode(cfg) == 'replaced' and Y.headers_mode(own) == 'ytdlp'
        before = Y.tally()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert counted(before) == {'calls': 1, 'without_login': 1}, counted(before)
        assert [a for a in calls()[0] if a.startswith(('User-Agent:', 'Accept:'))] == ['User-Agent:' + C.UA, 'Accept:*/*'], calls()
        assert r['rc'] == 0 and not blocked and r['attempts'] == ['direct: ok'], r['attempts']
        assert len(calls()) == 1 and agent(calls()[0]) == 'User-Agent:' + C.UA and '--cookies' not in calls()[0], calls()
        assert not Y.page_fails_now() and not YC.preferred()

        # with yt-dlp's own headers the same machine loses the page, is refused, and has to ask an account; the
        # call with a login carries none of the plain headers
        fresh()
        r, blocked = Y.call(url, meta, 30, own)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: ok'], r['attempts']
        assert r['errors'][0]['page'] == ['connection_closed'] and Y.page_fails_now(), r['errors']
        assert [agent(c) for c in calls()] == [None, None, None] and '--cookies' in calls()[-1], calls()
        # … and with the plain ones, the call with a login that follows a refusal is still left as it was
        fresh()
        os.environ.update(SMF_FAKE_PAGE='dropped', SMF_FAKE_NEEDS_LOGIN='1')
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: ok'], r['attempts']
        assert [agent(c) for c in calls()] == ['User-Agent:' + C.UA] * 2 + [None], calls()
        os.environ.pop('SMF_FAKE_PAGE')
        os.environ.pop('SMF_FAKE_NEEDS_LOGIN')

        # the page comes and the bot check refuses the call all the same, as it does now and then on that machine:
        # the call with a login leaves the page out and names the player from its first try, so nothing is
        # remembered about a page that fails and the next call starts without a login again once the login's turn
        # as the first step is over
        fresh()
        os.environ.update(SMF_FAKE_PAGE='agent', SMF_FAKE_NEEDS_LOGIN='1')
        pin = cfg['ytdlp']['player']['pin']
        before = Y.tally()
        r, blocked = Y.call(url, meta, 30, cfg)
        assert counted(before) == {'calls': 1, 'with_login': 1, 'bot_checks': 2}, counted(before)
        assert r['rc'] == 0 and r['attempts'] == ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 1: ok'], r['attempts']
        login_arg = next(a for a in calls()[-1] if a.startswith('youtube:'))
        assert login_arg == f'youtube:player_client=default,-web_embedded;player_skip=webpage;player_js_version={pin}', login_arg
        assert 'page' not in r['errors'][0] and not Y.page_fails_now() and YC.preferred(), r['errors']
        # the same machine with yt-dlp's own headers: the call without a login loses the page, and the machine remembers
        fresh()
        r, blocked = Y.call(url, meta, 30, own)
        assert r['attempts'][-1] == 'direct cookie 1: ok' and Y.page_fails_now(), r['attempts']
        os.environ.pop('SMF_FAKE_PAGE')
        os.environ.pop('SMF_FAKE_NEEDS_LOGIN')

        # metadata is answered without a login, the download is not: it is asked once with a login, past the other
        # clients, and the login is then asked first for a while
        fresh()
        os.environ['SMF_FAKE_DL_NEEDS_LOGIN'] = '1'
        r, blocked = Y.call(url, meta, 30, cfg)
        assert r['attempts'] == ['direct: ok'], r['attempts']
        before = Y.tally()
        r, blocked = Y.call(url, download(), 30, cfg)
        assert r['rc'] == 0 and not blocked and r['attempts'] == ['direct: error', 'direct cookie 1: ok'], r['attempts']
        assert counted(before) == {'calls': 1, 'with_login': 1}, counted(before)      # the login got it: one call, answered
        assert r['errors'][0]['said'].startswith('ERROR: unable to download video data: HTTP Error 403'), r['errors']
        assert (out / 'x.mp4').exists() and YC.preferred()
        r, blocked = Y.call(url, download(), 30, cfg)
        assert r['attempts'] == ['direct cookie 1: ok'], r['attempts']

        # a download that fails with a login too is an answer about the video: nothing is blocked, no cookie rests,
        # and the login is not asked first after it
        fresh()
        os.environ.pop('SMF_FAKE_DL_NEEDS_LOGIN')
        os.environ['SMF_FAKE_MAX_SECTION_H'] = '360'
        r, blocked = Y.call(url, download(480), 30, cfg)
        assert r['rc'] != 0 and not blocked and r['attempts'] == ['direct: error', 'direct cookie 1: error'], r['attempts']
        assert not YC.preferred() and YC.summary(cfg)['resting'] == 0 and not Y.blocked_now()
        r, blocked = Y.call(url, download(360), 30, cfg)
        assert r['rc'] == 0 and r['attempts'] == ['direct: ok'], r['attempts']

        # no account on the machine: the failed download is the answer, as before
        fresh()
        sh.rmtree(pool)
        before = Y.tally()
        r, blocked = Y.call(url, download(480), 30, cfg)
        assert r['rc'] != 0 and not blocked and r['attempts'] == ['direct: error'], r['attempts']
        assert counted(before) == {'calls': 1, 'not_answered': 1}, counted(before)
    finally:
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        sh.rmtree(pool, ignore_errors=True)
        sh.rmtree(out, ignore_errors=True)
        for f in state_files:
            f.unlink(missing_ok=True)


def test_watch_page_asked_the_way_ytdlp_asks():
    """On a Muse machine the watch page came with two plain headers every time, and with yt-dlp's own headers nearly
    never; which of yt-dlp's headers stopped it changed from one run to the next. doctor asks the page through
    yt-dlp's network code with yt-dlp's headers and with the plain two, and says when they differ; the helper can ask
    one header at a time, and the first answer with no redirect followed. One call without a login, asked as a shot
    asks (plain headers, through ytdlp_run.py), says whether such a call is answered at all."""
    import copy
    import http.server
    import importlib.util
    import threading
    import urllib.parse
    import doctor as D
    from smflib import ytdlp as Y, ytdlp_run as R

    # the reading of the two forms doctor asks, from answers as smflib/ytpages.py gives them
    no, yes = {'ok': False, 'error': 'TransportError: x'}, {'ok': True, 'status': 200}
    neither = {'http_handler': 'Requests', 'forms': {'as_ytdlp': no, 'plain_headers': no}}
    assert D.page_forms_reading(None) is None and D.page_forms_reading({'skipped': 'x'}) is None
    assert D.page_forms_reading({'ok': False, 'error': 'yt-dlp cannot be used from this Python'}) is None
    assert D.page_forms_reading({'forms': {'as_ytdlp': no}}) is None                # the plain form was not asked
    assert D.page_forms_reading({'forms': {'as_ytdlp': yes, 'plain_headers': yes}}) is None
    said = D.page_forms_reading({'forms': {'as_ytdlp': no, 'plain_headers': yes}})
    assert said.endswith("answered with the two plain headers, not with yt-dlp's own. Calls without a login carry the plain "
                         'ones (ytdlp.headers)'), said
    assert 'the other way round' in D.page_forms_reading({'forms': {'as_ytdlp': yes, 'plain_headers': no}})
    assert D.page_forms_reading(neither).endswith("answered neither with yt-dlp's own headers nor with the two plain ones")

    # what a call without a login sends, and what ytdlp_run.py does with yt-dlp's table of default headers
    plain_cfg = copy.deepcopy(C.config())
    plain_cfg['tools']['ytdlp'] = []
    plain_cfg['ytdlp'].update(pace_s=0, ca_certs='system')
    theirs_cfg, program = copy.deepcopy(plain_cfg), copy.deepcopy(plain_cfg)
    theirs_cfg['ytdlp']['headers'] = 'ytdlp'         # yt-dlp's own headers, as before
    program['tools']['ytdlp'] = ['yt-dlp']           # a yt-dlp that is a program of its own
    spec = Y.plain_headers(plain_cfg)
    assert plain_cfg['ytdlp']['headers'] == 'plain' and Y.plain_headers(theirs_cfg) is None
    assert spec == {'drop': ['Sec-Fetch-Mode', 'Accept-Language'], 'set': {'User-Agent': C.UA, 'Accept': '*/*'}}, spec
    assert [Y.headers_mode(c) for c in (plain_cfg, theirs_cfg, program)] == ['plain', 'ytdlp', 'replaced']
    table = {'User-Agent': 'theirs', 'Accept': 'text/html', 'Accept-Language': 'en', 'Sec-Fetch-Mode': 'navigate'}
    assert R.edit(dict(table), spec) == {'User-Agent': C.UA, 'Accept': '*/*'} and R.edit(dict(table), None) == table
    assert R.edit(dict(table), {'drop': ['Not-There'], 'set': {'X-New': 1}}) == dict(table, **{'X-New': '1'})
    url0 = 'https://www.youtube.com/watch?v=GOODVIDEO01'
    started = Y.cli(plain_cfg, ['-J', url0], plain=True)
    assert started[:4] == [sys.executable, str(Y.LAUNCHER), '--smf-headers', json.dumps(spec, sort_keys=True)], started
    assert '-m' not in started and '--add-headers' not in started and started[-2:] == ['-J', url0], started
    assert Y.cli(plain_cfg, ['-J', url0])[:3] == [sys.executable, '-m', 'yt_dlp']               # any other call: yt-dlp as it is
    assert Y.cli(theirs_cfg, ['-J', url0], plain=True) == Y.cli(theirs_cfg, ['-J', url0])
    with_login = Y.cli(plain_cfg, ['-J', url0], cookies='jar.txt', plain=True)                  # a login keeps yt-dlp's own
    assert with_login[:3] == [sys.executable, '-m', 'yt_dlp'] and '--smf-headers' not in with_login and '--cookies' in with_login
    replaced = Y.cli(program, ['-J', url0], plain=True)
    assert replaced[0] == 'yt-dlp' and [x for x in replaced if x.startswith(('User-Agent:', 'Accept:'))] == [
        'User-Agent:' + C.UA, 'Accept:*/*'] and replaced.count('--add-headers') == 2, replaced

    # the one call without a login of doctor: asked as a shot asks, read like any other call
    watch, ran = url0, []
    bot = "ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies for authentication."

    def canned(rc, out='', err=''):
        def run(cmd, timeout):
            ran.append([str(c) for c in cmd])
            return {'rc': rc, 'out': out, 'err': err, 'timed_out': False, 'dur': 1.24}
        return run

    info = json.dumps({'formats': [{'format_id': '313', 'height': 2160, 'vcodec': 'vp9'}, {'format_id': '18', 'height': 360, 'vcodec': 'avc1'},
                                   {'format_id': 'sb0', 'height': 180, 'vcodec': 'none'}]})
    w = D.without_login(plain_cfg, watch, canned(0, info))
    assert w == {'headers': 'plain', 'answer': 'ok', 'page': None, 's': 1.2, 'formats': 3, 'max_height': 2160}, w
    assert ran[-1] == Y.cli(plain_cfg, ['-J', '--skip-download', watch], plain=True) and '--cookies' not in ran[-1], ran[-1]
    assert not any(a.startswith('youtube:') for a in ran[-1])               # no client and no player named
    said = D.without_login_reading(w)
    assert said.startswith('a YouTube call without a login, with the two plain headers of ytdlp.headers, was answered on '
                           'this machine: 3 formats up to 2160p. Shots ask this way first') and 'cleared' not in said, said
    assert 'was cleared, so the YouTube probe below started as a shot does' in D.without_login_reading(dict(w, memory_cleared=True))
    w = D.without_login(theirs_cfg, watch, canned(1, '', bot))
    assert ran[-1][:3] == [sys.executable, '-m', 'yt_dlp'] and w['headers'] == 'ytdlp' and w['answer'] == 'bot_check' and w['page'] is None, w
    assert w['said'].startswith('ERROR: [youtube] x: Sign in to confirm') and 'warnings' not in w, w
    said = D.without_login_reading(w)
    assert said == "a YouTube call without a login, with yt-dlp's own headers, got its watch page and was refused by the bot check", said
    # one refusal is no verdict on the address: what the probe that followed got is read with it
    said = D.without_login_reading(w, {'metadata': True, 'attempts': ['direct: ok']})
    assert said.endswith('yet the same call was answered moments later in the YouTube probe (youtube.attempts): the bot check '
                         'comes and goes on this address. A call that meets it goes on to the next client, then to a step '
                         'with a login'), said
    said = D.without_login_reading(w, {'metadata': True, 'attempts': ['direct: bot_check', 'direct web_embedded: bot_check', 'direct cookie 2: ok']})
    assert said.endswith('refused by the bot check; the YouTube probe that followed was answered with a login (youtube.attempts)'), said
    assert D.without_login_reading(w, {'metadata': False, 'attempts': ['direct: bot_check']}).endswith('refused by the bot check')
    lost = ('WARNING: [youtube] x: Unable to download webpage: HTTP Error 429: Too Many Requests (caused by <HTTPError 429: '
            'Too Many Requests>)\n' + bot)
    w = D.without_login(plain_cfg, watch, canned(1, '', lost))
    assert w['answer'] == 'bot_check' and w['page'] == ['http_429'] and len(w['warnings']) == 1, w
    assert 'did not get the watch page (http_429) and ended with bot_check: shots fall back' in D.without_login_reading(w)
    w = D.without_login(plain_cfg, watch, canned(1, '', 'ERROR: [youtube] x: Video unavailable'))
    assert w['answer'] == 'error' and D.without_login_reading(w).endswith('ended with error: ERROR: [youtube] x: Video unavailable'), w
    assert D.without_login_reading({'skipped': 'x'}) is None
    w = D.without_login(program, watch, canned(0, info))
    assert w['headers'] == 'replaced' and ran[-1][0] == 'yt-dlp' and 'with User-Agent and Accept replaced' in D.without_login_reading(w), w

    # what yt-dlp said about the page inside its own call (as on that Muse machine: HTTP 429, then the retry cut off),
    # set against the page asked on its own a moment earlier
    cut_off = "('Unable to connect to proxy', RemoteDisconnected('Remote end closed connection without response'))"
    muse = ('WARNING: [youtube] x: Unable to download webpage: HTTP Error 429: Too Many Requests (caused by <HTTPError '
            f'429: Too Many Requests>)\nWARNING: [youtube] {cut_off}. Retrying (1/1)...\n'
            f"WARNING: [youtube] x: Unable to download webpage: {cut_off}\nERROR: [youtube] x: Sign in to confirm you're not a bot.")
    assert Y.page_said(muse) == ['http_429', 'connection_closed'], Y.page_said(muse)
    assert Y.page_said('ERROR: unable to download video data: HTTP Error 429: Too Many Requests') == [] and Y.page_said(None) == []
    assert Y.page_said('WARNING: [youtube] x: Unable to download webpage: HTTP Error 403: Forbidden') == ['http_403']
    assert Y.page_said('WARNING: [youtube] x: Unable to download webpage: The read operation timed out') == ['timeout']
    assert Y.page_said("WARNING: [youtube] x: Unable to download webpage: ('Unable to connect to proxy', "
                       "OSError('Tunnel connection failed: 403 Forbidden'))") == ['proxy_refused']
    assert Y.page_said('WARNING: [youtube] x: Unable to download webpage: something new') == ['other']
    y = {'errors': [{'attempt': 'direct', 'answer': 'bot_check', 'page': ['http_429', 'connection_closed']},
                    {'attempt': 'direct web_embedded', 'answer': 'client_error', 'page': ['connection_closed']},
                    {'attempt': 'proxy 1', 'answer': 'bot_check', 'page': ['timeout']}]}
    alone = {'watch_page': {'ok': True}, 'through_ytdlp': {'http_handler': 'Requests', 'forms': {'as_ytdlp': yes}}}
    said = D.watch_page_reading(y, alone)
    assert said.startswith('in the YouTube call yt-dlp did not get the watch page: YouTube answered it with HTTP 429 (too '
                           'many requests from this address); then the connection was closed before the page came'), said
    assert 'the page is not closed to yt-dlp, YouTube limits how often this address may ask its pages. While' in said, said
    assert 'no answer came in time' not in said and said.endswith('(youtube.player)'), said      # a proxy's page is not this machine's
    said = D.watch_page_reading({'errors': y['errors'][1:]}, alone)
    assert 'it comes at some times and not at others' in said and '429' not in said, said
    said = D.watch_page_reading({'errors': [{'attempt': 'direct', 'page': ['http_403', 'other']}]},
                                {'watch_page': {'ok': False}, 'through_ytdlp': {'skipped': 'x'}})
    assert 'YouTube answered it with HTTP 403; then it was not fetched (youtube.errors' in said, said
    assert 'Plain HTTP did not get it either (youtube_pages.watch_page). While' in said and 'not closed' not in said, said
    said = D.watch_page_reading({'errors': None}, {'watch_page': {'ok': True}, 'through_ytdlp': neither})
    assert said.startswith('yt-dlp did not get the watch page from this machine a short while ago') and 'Plain HTTP' not in said, said
    if importlib.util.find_spec('yt_dlp') is None:
        return 'SKIP: yt_dlp not installed (the requests themselves were not made)'

    seen, sorry, drop = [], [], {'when': 'never'}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def empty(self, status, to=None):
            self.send_response(status)
            if to:
                self.send_header('Location', to)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q, h = dict(urllib.parse.parse_qsl(u.query)), self.headers
            if u.path.startswith('/sorry'):          # where a browser that is not believed is sent: that page answers 429
                sorry.append(u.path)
                return self.empty(429)
            seen.append({'query': q, 'agent': h.get('User-Agent'), 'mode': h.get('Sec-Fetch-Mode'),
                         'language': h.get('Accept-Language'), 'accept': h.get('Accept')})
            browser = h.get('Sec-Fetch-Mode') is not None
            if drop['when'] == 'sorry' and browser:
                return self.empty(302, '/sorry/index?continue=x')
            if drop['when'] == 'mode' and browser:
                self.close_connection = True         # the connection is closed without an answer, as that proxy did
                return
            body = b'<html>ytInitialPlayerResponse = {};</html>'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = copy.deepcopy(plain_cfg)
    url = f'http://127.0.0.1:{srv.server_address[1]}/watch?v=GOODVIDEO01'
    heads = ('sec_fetch_mode', 'accept_language', 'accept', 'user_agent')
    names = (['as_ytdlp', 'plain_headers'] + [f'plain_plus_{h}' for h in heads] + [f'ytdlp_minus_{h}' for h in heads]
             + ['plain_headers_again', 'as_ytdlp_again'])
    cut_at_mode = ['plain_headers', 'plain_plus_accept_language', 'plain_plus_accept', 'plain_plus_user_agent',
                   'ytdlp_minus_sec_fetch_mode', 'plain_headers_again']

    def forms(when, everything=False):
        """The helper as doctor runs it (two forms), or with --all (every form, then the first answer)."""
        seen.clear()
        sorry.clear()
        drop['when'] = when
        if everything:
            r = C.run([sys.executable, ROOT / 'scripts' / 'smflib' / 'ytpages.py', '--url', url, '--ua', C.UA, '--gap', 0, '--all'], 120)
            t = json.loads([ln for ln in r['out'].splitlines() if ln.startswith('{')][-1])
        else:
            t = D.ytdlp_page_forms(cfg, url)
        assert t.get('ok') and t['yt_dlp'] and t['http_handler'] in ('Requests', 'Urllib'), t
        return t, [k for k, v in t['forms'].items() if v.get('ok')]

    try:
        # doctor: two requests, with yt-dlp's own headers and with the plain two, each with what yt-dlp adds to the address
        t, ok = forms('never')
        assert ok == ['as_ytdlp', 'plain_headers'] and list(t['forms']) == ok and len(seen) == 2 and 'first_hop' not in t, t
        assert D.page_forms_reading(t) is None
        row, theirs = t['forms']['as_ytdlp'], t['headers']['ytdlp']
        assert row['status'] == 200 and row['watch_page'] is True and row['bytes'] == 42, row
        assert set(theirs) == {'User-Agent', 'Accept', 'Accept-Language', 'Sec-Fetch-Mode'} and theirs['User-Agent'] != C.UA, theirs
        assert t['agent_from'] in ('defaults', 'extractor') and t['headers']['plain'] == {'User-Agent': C.UA, 'Accept': '*/*'}, t
        plain = {'query': {'v': 'GOODVIDEO01', 'bpctr': '9999999999', 'has_verified': '1'}, 'agent': C.UA, 'mode': None,
                 'language': None, 'accept': '*/*'}
        whole_set = dict(plain, agent=theirs['User-Agent'], mode='navigate', language=theirs['Accept-Language'], accept=theirs['Accept'])
        assert seen == [whole_set, plain], seen
        # a request that carries Sec-Fetch-Mode is cut off: the plain one comes, and the note says so
        t, ok = forms('mode')
        assert ok == ['plain_headers'] and t['forms']['as_ytdlp']['error'] and len(seen) == 2, t
        assert D.page_forms_reading(t).endswith('Calls without a login carry the plain ones (ytdlp.headers)')

        # by hand, --all: every form, one request each, with exactly the headers its name says; then the first answer
        # with yt-dlp's headers and with the plain ones, no redirect followed
        t, ok = forms('never', everything=True)
        assert ok == names and list(t['forms']) == names and len(seen) == len(names) + 2, (list(t['forms']), len(seen))
        sent, theirs = dict(zip(names + ['hop_ytdlp', 'hop_plain'], seen)), t['headers']['ytdlp']   # its User-Agent is drawn anew in every run
        whole_set = dict(plain, agent=theirs['User-Agent'], mode='navigate', language=theirs['Accept-Language'], accept=theirs['Accept'])
        assert sent['plain_headers'] == plain and sent['plain_headers_again'] == plain, sent['plain_headers']
        assert sent['plain_plus_sec_fetch_mode'] == dict(plain, mode='navigate'), sent['plain_plus_sec_fetch_mode']
        assert sent['plain_plus_accept_language'] == dict(plain, language=theirs['Accept-Language'])
        assert sent['plain_plus_accept'] == dict(plain, accept=theirs['Accept'])
        assert sent['plain_plus_user_agent'] == dict(plain, agent=theirs['User-Agent'])
        assert sent['as_ytdlp'] == whole_set and sent['as_ytdlp_again'] == whole_set, sent['as_ytdlp']
        assert sent['ytdlp_minus_sec_fetch_mode'] == dict(whole_set, mode=None)
        assert sent['ytdlp_minus_accept_language'] == dict(whole_set, language=None)
        assert sent['ytdlp_minus_accept'] == dict(whole_set, accept='*/*')
        assert sent['ytdlp_minus_user_agent'] == dict(whole_set, agent=C.UA)
        assert sent['hop_ytdlp'] == whole_set and sent['hop_plain'] == plain, (sent['hop_ytdlp'], sent['hop_plain'])
        hop = t['first_hop']
        assert hop['ytdlp']['answered'] and hop['ytdlp']['status'] == 200 and 'to' not in hop['ytdlp'] and hop['plain']['status'] == 200, hop
        t, ok = forms('mode', everything=True)
        assert ok == cut_at_mode and t['first_hop']['ytdlp']['answered'] is False and t['first_hop']['plain']['status'] == 200, t
        # a request that looks like a browser's is sent on to a "sorry" page that answers 429: yt-dlp follows and
        # reports the 429; the first answer shows that the page itself was not refused but sent elsewhere
        t, ok = forms('sorry', everything=True)
        assert ok == cut_at_mode and t['forms']['as_ytdlp']['status'] == 429 and sorry, t['forms']['as_ytdlp']
        assert t['first_hop']['ytdlp'] == dict(t['first_hop']['ytdlp'], answered=True, status=302, to='127.0.0.1/sorry/index'), t['first_hop']

        # yt-dlp itself, started as a call without a login is: through ytdlp_run.py its requests carry the two plain
        # headers and nothing else of its defaults; started as it is, they carry its own
        for as_plain, want in ((False, ('navigate', theirs['Accept-Language'], theirs['Accept'])), (True, (None, None, '*/*'))):
            seen.clear()
            drop['when'] = 'never'
            r = C.run(Y.cli(cfg, ['--proxy', '', url], plain=as_plain), 60)
            assert seen and r['rc'] != 0 and 'Unsupported URL' in r['err'], r      # the page came; it is no video page
            assert all((s['mode'], s['language'], s['accept']) == want for s in seen), (as_plain, seen)
            assert all((s['agent'] == C.UA) == as_plain for s in seen), (as_plain, seen)
    finally:
        srv.shutdown()
        srv.server_close()


def test_doctor_reading():
    """The parts of doctor.py that turn answers into a verdict."""
    import doctor as D
    cfg = C.config()
    groups = dict(D.engine_groups(cfg, 'image'))
    assert list(groups) == ['web', 'archive', 'backup'] and 'flickr' in groups['archive'], groups
    assert [n for n, _e in D.engine_groups(cfg, 'video')] == ['round1', 'round2']
    resp = {'results': [{'engine': 'bing images', 'img_src': 'http://x/a.jpg'}, {'engine': 'flickr', 'img_src': 'http://x/b.jpg'},
                        {'engine': 'bing images', 'url': 'http://x/page'}],
            'unresponsive_engines': [['google images', 'access denied'], ['artic', 'access denied']]}
    per, silent, stray = D.summarize_group(resp, ['google images', 'bing images'], 'image')
    assert per == {'bing images': 1, 'flickr': 1} and silent == ['google images'] and stray == ['artic', 'flickr'], (per, silent, stray)
    issuer = ((('countryName', 'US'),), (('organizationName', 'Example Trust'),), (('commonName', 'Proxy CA 1'),))
    assert D.cert_name(issuer) == 'O=Example Trust, CN=Proxy CA 1' and D.cert_name(None) is None
    assert D.youtube_problem({'metadata': True, 'section': True}) is None
    assert 'no CA list' in D.youtube_problem({'metadata': False, 'blocked': True, 'detail': 'tls_untrusted: ERROR: …'})
    assert 'refuses this IP' in D.youtube_problem({'metadata': False, 'blocked': True, 'detail': 'ERROR: Sign in to confirm'})
    assert D.youtube_problem({'metadata': False, 'detail': 'ERROR: Video unavailable'}) == 'YouTube metadata failed: ERROR: Video unavailable'
    both = D.youtube_problem({'metadata': True, 'section': False, 'section_detail': 'timeout', 'whole_video': False,
                              'whole_video_detail': 'ERROR: HTTP Error 403'})
    assert 'no download does' in both and 'timeout' in both and '403' in both, both
    assert D.youtube_problem({'metadata': True, 'section': False, 'section_detail': 'timeout', 'whole_video': True}) is None
    extra = cfg['ytdlp']['extra_args']
    assert isinstance(extra, list) and all(isinstance(x, str) for x in extra), extra

    real, replies = C.http_get, [OSError('refused'), (b'x' * 3000, 'http://b.example/p.jpg', 'image/jpeg; charset=binary')]

    def fake_get(url, **_kw):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    C.http_get = fake_get
    try:
        got = D.picture_fetch(['http://a.example/p.jpg', 'http://b.example/p.jpg', 'http://c.example/p.jpg'])
        assert got['ok'] and got['host'] == 'b.example' and got['bytes'] == 3000 and got['content_type'] == 'image/jpeg', got
        replies[:] = [OSError('refused')]
        got = D.picture_fetch(['http://a.example/p.jpg'])
        assert not got['ok'] and got['host'] == 'a.example' and 'refused' in got['error'], got
        assert not D.picture_fetch([])['ok']
    finally:
        C.http_get = real

    names = D.other_clients()
    assert 1 <= len(names) <= D.LADDER_TRIES and set(names) <= set(D.CLIENT_LADDER), names
    assert 'web_embedded' not in D.other_clients({'web_embedded'})


def test_doctor_client_ladder():
    """When YouTube refuses the default clients, doctor tries others and stops at the first one that is answered."""
    import copy
    import doctor as D
    cfg = copy.deepcopy(C.config())
    cfg['tools']['ytdlp'] = [sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')]
    cfg['ytdlp'].update(pace_s=0, ca_certs='system')
    keep = {k: os.environ.get(k) for k in ('SMF_FAKE_CLIENT', 'SMF_FAKE_BASE')}
    real = D.other_clients
    D.other_clients = lambda skip=(): ['android_vr', 'web_embedded', 'tv_simply']
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_CLIENT='web_embedded')
    try:
        rows = D.client_ladder(cfg, 'https://www.youtube.com/watch?v=GOODVIDEO01')
        assert [r['client'] for r in rows] == ['android_vr', 'web_embedded'], rows
        assert not rows[0]['ok'] and rows[0]['error'].startswith('ERROR: [youtube] x: Sign in to confirm'), rows[0]
        assert rows[1] == {'client': 'web_embedded', 'ok': True, 'max_height': 1080, 'storyboard': True}, rows[1]
        os.environ['SMF_FAKE_CLIENT'] = 'nobody'
        rows = D.client_ladder(cfg, 'https://www.youtube.com/watch?v=GOODVIDEO01')
        assert len(rows) == 3 and not any(r['ok'] for r in rows), rows
    finally:
        D.other_clients = real
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def test_doctor_ffmpeg_steps():
    """doctor runs the ffmpeg work of the video steps on its probe file and names what fails."""
    try:
        from PIL import Image  # noqa: F401
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import doctor as D
    cfg = C.config()
    fake = str(ROOT / 'tests' / 'fakes' / 'fake_ff.py')
    keep = {k: list(cfg['tools'][k]) for k in ('ffmpeg', 'ffprobe')}
    cfg['tools'].update(ffmpeg=[sys.executable, fake, 'ffmpeg'], ffprobe=[sys.executable, fake, 'ffprobe'])
    try:
        src = TMP / 'probe_section.mp4'
        src.write_bytes(b'\0' * 20000)
        got = D.ffmpeg_steps(cfg, src)
        assert got == {'libx264': True, 'av1_decoders': ['libdav1d'], 'frames': 8, 'sheet': True, 'scene_scan': True,
                       'cut': {'w': 1920, 'h': 1080, 'dur': 26.0}, 'ok': True}, got
        work = C.cache_dir('doctor')                         # the next run starts by emptying what this one left:
        assert (work / 'frames').is_dir() and any(work.glob('*.jpg')), 'the first run leaves a folder and files'
        D.clear_dir(work)                                    # a folder among the files must not stop it
        assert work.is_dir() and not list(work.glob('*'))
        assert D.ffmpeg_steps(cfg, src)['ok'], 'a second run works'
    finally:
        cfg['tools'].update(keep)
    assert D.youtube_problem({'metadata': True, 'section': True, 'ffmpeg_steps': got}) is None
    bad = dict(got, cut=False, libx264=False, ok=False)
    why = D.youtube_problem({'metadata': True, 'section': True, 'ffmpeg_steps': bad})
    assert 'cut failed' in why and 'no libx264' in why, why


def test_clip_download_heights_and_video_debug():
    """The clip is asked at clip_max_height, then at the retry heights; what failed is kept. Every section download
    names the encoder. doctor.py video reports formats, picks and a section per height."""
    import copy
    import doctor as D
    import video_clip as VC
    from smflib import ytdlp as Y
    glob = C.config()
    keep_tools = {k: list(glob['tools'][k]) for k in ('ffmpeg', 'ffprobe', 'ytdlp')}
    keep_pace = glob['ytdlp']['pace_s']
    fake_ff = str(ROOT / 'tests' / 'fakes' / 'fake_ff.py')
    glob['tools'].update(ffmpeg=[sys.executable, fake_ff, 'ffmpeg'], ffprobe=[sys.executable, fake_ff, 'ffprobe'],
                         ytdlp=[sys.executable, str(ROOT / 'tests' / 'fakes' / 'fake_ytdlp.py')])
    glob['ytdlp']['pace_s'] = 0
    cfg = copy.deepcopy(glob)
    url = 'https://www.youtube.com/watch?v=GOODVIDEO01'
    log = TMP / 'fake_clip.log'
    names = ('SMF_FAKE_MAX_SECTION_H', 'SMF_FAKE_BASE', 'SMF_FAKE_LOG')
    keep = {k: os.environ.get(k) for k in names}
    os.environ.update(SMF_FAKE_BASE='http://127.0.0.1:9', SMF_FAKE_LOG=str(log))

    def left(margin=0.0):
        return 100.0 - margin

    try:
        out = TMP / 'clip_a.mp4'
        path, blocked, failed = VC.download_clip(url, 5.0, 10.5, out, left, cfg)
        assert path == str(out) and not blocked and failed == [], (path, failed)
        call = [json.loads(ln) for ln in log.read_text(encoding='utf-8').splitlines()][-1]
        assert call[call.index('--downloader-args') + 1] == 'ffmpeg_o:-c:v libx264 -preset veryfast -crf 18 -an', call
        # the clip: the highest resolution first, H.264 only between equals
        assert call[call.index('-f') + 1] == 'bv*[height<=1080]/b[height<=1080]/wv*/w' and '--force-keyframes-at-cuts' in call, call
        assert call[call.index('-S') + 1] == 'res,codec:h264', call
        # frames to read: H.264 unless it is much smaller than asked
        assert Y.select(480) == ['-f', 'bv*[height<=480][height>=336][vcodec^=avc1]/bv*[height<=480]/b[height<=480]/wv*/w']

        os.environ['SMF_FAKE_MAX_SECTION_H'] = '720'         # 1080p is refused, 720p works
        out = TMP / 'clip_b.mp4'
        path, blocked, failed = VC.download_clip(url, 5.0, 10.5, out, left, cfg)
        assert path == str(out) and failed == [{'height': 1080, 'error': 'ERROR: unable to download video data: HTTP Error 403: Forbidden'}], failed

        os.environ['SMF_FAKE_MAX_SECTION_H'] = '0'           # nothing downloads: the caller cuts from the fine section
        path, blocked, failed = VC.download_clip(url, 5.0, 10.5, TMP / 'clip_c.mp4', left, cfg)
        assert path is None and not blocked and [f['height'] for f in failed] == [1080, 720], failed
        path, blocked, failed = VC.download_clip(url, 5.0, 10.5, TMP / 'clip_d.mp4', lambda margin=0.0: 30.0 - margin, cfg)
        assert path is None and [f['height'] for f in failed] == [1080], 'no time for a second height'

        os.environ['SMF_FAKE_MAX_SECTION_H'] = '720'
        rep = D.video_debug(cfg, url, 5.0, 10.0)
        assert rep['formats']['count'] == 2 and rep['max_height'] == 1080 and rep['client'] == 'default', rep
        assert list(rep['picks']) == ['1080', '720', '480'] and rep['picks']['1080'].startswith('137 | mp4'), rep['picks']
        assert [(s['asked_height'], s['ok']) for s in rep['sections']] == [(1080, False), (720, True), (480, True)], rep['sections']
        assert '403' in rep['sections'][0]['error'] and rep['sections'][1]['h'] == 1080 and not rep['ok'], rep['sections']
    finally:
        glob['tools'].update(keep_tools)
        glob['ytdlp']['pace_s'] = keep_pace
        for k, v in keep.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        (C.state_dir() / 'yt_client.json').unlink(missing_ok=True)
        (C.state_dir() / 'yt_block.json').unlink(missing_ok=True)


def test_picture_that_is_no_picture():
    """A download that is not a readable picture is named for what it is, not by a Python object address."""
    try:
        from PIL import Image
    except ImportError as e:
        return f'SKIP: {e.name} not installed'
    import io
    import image_full as IF
    assert IF.what_came(b'  <!DOCTYPE html><html><body>hotlink</body></html>', 'text/html; charset=utf-8') \
        == 'the server sent a web page (text/html, 50 bytes)'
    assert 'AVIF' in IF.what_came(b'\x00\x00\x00\x1cftypavif\x00\x00\x00\x00', 'image/avif')
    assert IF.what_came(b'', '') == 'the server sent nothing (no content type, 0 bytes)'
    assert 'no known picture format' in IF.what_came(b'\x01\x02\x03\x04' * 8, 'application/octet-stream')
    try:
        IF.open_image(b'<html><body>not found</body></html>', 'text/html')
        raise AssertionError('a web page must not open as a picture')
    except IF.NotAPicture as e:
        assert str(e).startswith('the server sent a web page (text/html') and 'BytesIO' not in str(e), e
    buf = io.BytesIO()
    Image.new('RGB', (40, 30), (10, 20, 30)).save(buf, 'PNG')
    assert IF.open_image(buf.getvalue(), 'image/png').size == (40, 30)

    real = C.http_get                                  # the picture address answers with a page, and so does og:image
    C.http_get = lambda url, **_kw: (b'<html><head></head><body>blocked</body></html>', url, 'text/html')
    try:
        raw, pic, note = IF.fetch({'img_src': 'http://cdn.example/a.jpg', 'page_url': 'http://shop.example/item'},
                                  C.config(), lambda: 30.0)
    finally:
        C.http_get = real
    assert raw is None and pic is None and note.startswith('the server sent a web page') and 'names no og:image' in note, note


def test_document_pages_by_printed_words():
    """Document shots: scanned pages of archive.org found by their printed words. Queries are written the way that
    search reads them (each term in quotes of its own), shortened until something answers; inside an item the page
    with the most different words wins; borrow-only books and films are left out."""
    from smflib import iatext as T
    assert T.relax('"dual cassette" "199.95"') == ['"dual cassette" "199.95"', '"199.95" "cassette" "dual"', '"199.95" "cassette"']
    assert T.relax('Radio Shack Realistic dual cassette deck $199.95 advertisement 1984 high-speed dubbing') == [
        '"Realistic" "199.95" "Radio" "Shack" "cassette"', '"Realistic" "199.95" "Radio"', '"Realistic" "199.95"']
    assert T.relax('"high-speed dubbing $199.95 less than many ordinary decks"')[:2] == [
        '"high-speed dubbing $199.95 less than many ordinary decks"', '"199.95" "high-speed" "dubbing" "ordinary" "less"']
    forms = T.relax('S. 1739 99th Congress 1985 "Home Audio Recording Act" bill text Mathias')
    assert forms[1] == '"Home Audio Recording Act" "1739" "99th" "Congress"' and forms[2] == '"Home Audio Recording Act"', \
        f'a bill number is no year: {forms}'
    assert T.telling('National Bureau of Standards evaluation of CBS Copycode system report 1988')[:3] == ['National', 'Standards', 'Copycode']
    assert T.relax('') == [] and len(T.relax('one two three four five six seven "a phrase" eight')) <= 5
    assert (T.era_window('1978-1980'), T.era_window('late 1980s'), T.era_window('1992-present'), T.era_window('1981'),
            T.era_window('undated')) == ((1978, 1980), (1980, 1989), (1992, 2100), (1981, 1981), None)

    def par(leaf, text):
        return {'text': text, 'par': [{'page': leaf, 'page_width': 2550, 'page_height': 3300}]}
    hit = '<IA_FTS_MATCH>{}</IA_FTS_MATCH>'.format
    rows = T.rank_leaves([par(2, 'CATALOG ' + hit('Realistic')), par(40, hit('Realistic') + ' stereo ' + hit('199.95')),
                          par(33, 'Dual-Cassette With ' + hit('High-Speed') + ' ' + hit('Dubbing') + ' only ' + hit('199.95')),
                          par(40, 'more ' + hit('Realistic')), {'text': 'no page', 'par': [{}]}], most=2)
    assert [r['leaf'] for r in rows] == [33, 2], 'the leaf with the rare words first; the front-matter match keeps second place'
    assert rows[0]['terms'] == 3 and rows[0]['text'].startswith('Dual-Cassette With High-Speed Dubbing') and rows[0]['w'] == 2550
    # a volume of hearings on a bill: the bill number stands on every page, in several OCR spellings; the words that
    # stand on one page only ("Be it enacted") name the printed bill
    volume = [par(n, hit('S. 1739') + ' was discussed, ' + hit('S- 1739') + ' and ' + hit('S$.1739')) for n in range(20, 60)]
    volume += [par(915, hit('Home Audio Recording Act') + ' ' + hit('S$.1739') + ' ' + hit('S.1739')),
               par(11, hit('S. 1739') + ' A BILL ' + hit('Be it enacted') + ' by the Senate'),
               par(11, 'may be cited as the ' + hit('Home Audio Recording Act')), par(2, hit('HOME AUDIO RECORDING ACT'))]
    rows = T.rank_leaves(volume, most=2)
    assert [r['leaf'] for r in rows] == [11, 2], [(r['leaf'], r['terms']) for r in rows]
    assert rows[0]['terms'] == 3, 'three OCR spellings of the bill number are one term'

    shot = {'doc_quote': 'one cent for each minute', 'doc_query': 'S. 1739 bill text', 'subject': {'era': '1985'}}
    assert T.shot_queries(shot, ['Mathias royalty hearing', 'blank tape levy', 'Senate Judiciary']) == [
        '"one cent for each minute"', 'S. 1739 bill text', 'Mathias royalty hearing', 'blank tape levy']
    assert T.shot_queries(shot, ['"blank tape" "one cent"'], own=True)[0] == '"blank tape" "one cent"', 'the judge own queries go first'
    assert T.shot_queries({}, ['only this']) == ['only this']
    assert T.shot_queries({'doc_query': 'Radio Shack Realistic dual cassette deck $199.95 advertisement 1984'},
                          ['Radio Shack Realistic dual cassette deck 199.95 ad', 'Realistic SCR dual cassette']) == [
        'Radio Shack Realistic dual cassette deck $199.95 advertisement 1984', 'Realistic SCR dual cassette'], \
        'two wordings that become the same search are asked once'

    asked = []

    def fake(url, timeout):
        asked.append(url)
        if url.startswith(T.FTS_URL):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)['q'][0]
            if q.startswith('"high-speed dubbing $199.95'):          # the plan's quote is not printed word for word
                return {'hits': {'total': 0, 'hits': []}}

            def item(ident, year, mediatype='texts', collection=('magazine_rack',), title=None):
                return {'_id': ident + '|x', 'highlight': {'text': ['{{{High-Speed}}} dubbing']},
                        'fields': {'identifier': [ident], 'filename': [ident + '_hocr_searchtext.txt.gz'], 'meta_year': [year],
                                   'meta_mediatype': [mediatype], 'meta_collection': list(collection),
                                   'meta_title': [title or f'Catalog {year}'], 'meta_publisher': ['Tandy']}}
            return {'hits': {'total': 474, 'hits': [item('cat1990', 1990), item('lendme', 1984, collection=('inlibrary',)),
                                                    item('film1984', 1984, mediatype='movies'), item('cat1984', 1984),
                                                    item('cat1984', 1984)]}}
        if '/metadata/' in url:
            ident = url.rsplit('/', 1)[1]
            return {'server': 'ia8.example', 'dir': f'/1/items/{ident}', 'files': [{'name': f'{ident}_jp2.zip'}]}
        if '/fulltext/inside.php' in url:
            return {'indexed': True, 'matches': [par(2, hit('199.95')), par(33, hit('High-Speed') + ' ' + hit('Dubbing') + ' ' + hit('199.95'))]}
        raise AssertionError(url)

    import urllib.parse
    real = T._get_json
    T._get_json = fake
    T._ONCE.clear()
    try:
        rows, info = T.candidates('"high-speed dubbing $199.95 less than many ordinary decks"', '1984', items=3,
                                  pages_per_item=2, left=lambda: 30.0)
    finally:
        T._get_json = real
    assert info['tried'] == ['"high-speed dubbing $199.95 less than many ordinary decks"', '"199.95" "high-speed" "dubbing" "ordinary" "less"']
    assert info['query'] == info['tried'][1] and info['items_found'] == 474 and info['pages'] == 4, info
    assert [r['title'] for r in rows] == ['Catalog 1984 (1984), scan page 33', 'Catalog 1984 (1984), scan page 2',
                                          'Catalog 1990 (1990), scan page 33', 'Catalog 1990 (1990), scan page 2'], \
        'the shot years first; the borrow-only book, the film and the repeated item are left out'
    r = rows[0]
    assert r['engine'] == 'archive.org text' and r['img_src'] == 'https://archive.org/download/cat1984/page/leaf33.jpg'
    assert r['thumbnail_src'].endswith('/page/leaf33_w400.jpg') and r['resolution'] == '2550x3300' and r['author'] == 'Tandy'
    assert r['url'] == 'https://archive.org/details/cat1984/page/leaf33' and r['content'].startswith('High-Speed Dubbing 199.95')
    assert sum('/metadata/' in u for u in asked) == 2, 'only the items that are kept are opened'
    assert r['key'] == 'iapage:cat1984/cat1984/33'
    seen = set()
    kept, count, dropped = searx.process(rows, 'image', 15, C.config()['blocklist'], [], seen, limits={'min_short': 400})
    assert len(kept) == 4 and count == {'archive.org text': 4} and kept[0]['declared_w'] == 2550, (count, dropped)
    again = [dict(rows[0], img_src=rows[0]['img_src'].replace('archive.org', 'ia601509.us.archive.org'))]
    kept, count, dropped = searx.process(again, 'image', 15, C.config()['blocklist'], [], seen, limits={'min_short': 400})
    assert kept == [] and dropped == {'duplicate': 1}, 'the same page from another server of the item is the same page'

    import search as S                                   # a document shot is told so, and archives come first
    doc = dict(SHOT, subject={'entity': 'Printed S. 1739', 'entity_type': 'document'}, allowed_sources=['document_page'])
    assert [g['name'] for g in S.round_groups(C.config(), 'image', doc)] == ['archive', 'web', 'backup']
    import shot as SH
    assert SH.brief({'shot': dict(doc, doc_quote='one cent for each minute')})['document_shot'] is True
    assert 'document_shot' not in SH.brief({'shot': SHOT})
    close_active()                                       # a document shot gets more time; a given limit is kept as given
    rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(doc, shot_id='t010_doc')))
    assert rc == 0 and j['clock']['limit_s'] == 300 and j['brief']['document_shot'] is True, j
    cli('shot.py', 'finish', '--force')
    rc, j = cli('shot.py', 'begin', '--shot', shot_file(dict(doc, shot_id='t010_doc2')), '--time-limit', '200')
    assert rc == 0 and j['clock']['limit_s'] == 200, j
    cli('shot.py', 'finish', '--force')


def test_bill_page_inside_its_volume():
    """The heading of a printed bill is set in large type that OCR misreads, so the bill number finds the testimony
    about the bill and never the bill's own page. The words a bill opens with are therefore searched inside every
    volume found, and the judge can ask inside one volume, by words or by leaf numbers."""
    import argparse
    import contextlib
    import io
    import urllib.parse
    import search as S
    from smflib import iatext as T
    from smflib import shotstate as SS
    tc = C.config()['image']['text_search']
    ask = ['"Be it enacted"']
    assert T.start_words({'subject': {'entity': 'Printed S. 1739, Home Audio Recording Act of 1985'}}, tc) == ask
    assert T.start_words({'subject': {'entity': '1981 congressional bill on home video recording'}}, tc) == ask
    assert T.start_words({'subject': {'entity': 'H.R. 4808 as introduced'}}, tc) == ask
    assert T.start_words({'subject': {'entity': 'Radio Shack 1984 catalog page, compact dual cassette deck, actual price'}}, tc) == []
    assert T.start_words({'subject': {'entity': 'a bill'}}, {'starts': [{'when': '(', 'ask': ['x']}]}) == [], 'a broken pattern asks nothing'
    assert T.start_words({}, tc) == [] and T.start_words({'subject': {'entity': 'a bill'}}, {}) == []

    assert T.parse_volume('hear1986') == ('hear1986', 'hear1986') and T.parse_volume('art-10/Art10') == ('art-10', 'Art10')
    assert T.parse_volume('iapage:art-10/Art10/2') == ('art-10', 'Art10')
    assert T.parse_volume('iapage:box/sub/book/14') == ('box', 'sub/book')
    assert T.parse_volume('https://archive.org/details/hear1986/page/leaf11') == ('hear1986', 'hear1986')
    assert T.parse_volume('two words') is None and T.parse_volume('') is None
    assert T.parse_leaves('9-12,18') == [9, 10, 11, 12, 18] and T.parse_leaves('11') == [11] and T.parse_leaves('x') == []
    assert T.parse_leaves('1-100', 16) == list(range(1, 17)) and T.parse_leaves('12-9') == [9, 10, 11, 12]

    def par(leaf, text, w=2600):
        return {'text': text, 'par': [{'page': leaf, 'page_width': w, 'page_height': 4200}]}
    hit = '<IA_FTS_MATCH>{}</IA_FTS_MATCH>'.format
    testimony = [par(n, 'when you introduced ' + hit('S. 1739')) for n in range(30, 70)]
    testimony += [par(37, 'the ' + hit('Home Audio Recording Act')), par(2, hit('HOME AUDIO RECORDING ACT'))]
    main = T.rank_leaves(testimony, None)
    assert len(main) == 41 and [r['leaf'] for r in main[:2]] == [37, 2]
    opening = [par(11, 'and for other purposes. 1 ' + hit('Be it enacted') + ' by the Senate and House of Representa-')]
    assert [r['leaf'] for r in T.start_rows(opening, main)] == [11]
    several = [par(n, hit('Be it enacted')) for n in (90, 12, 37, 21, 80)]
    assert [r['leaf'] for r in T.start_rows(several, main, most=3)] == [37, 12, 21], \
        'a start that also holds the words of the query first, the others in the order of the volume'
    assert T.start_rows([par(n, hit('Be it enacted')) for n in range(100, 140)], main) == [], \
        'words that stand under every bill of a volume mark no place in it'
    assert T.start_rows([], main) == []

    asked = []

    def fake(url, timeout):
        asked.append(url)
        if url.startswith(T.FTS_URL):
            return {'hits': {'total': 62, 'hits': [{'_id': 'hear1986|x', 'highlight': {'text': ['{{{S. 1739}}}']}, 'fields': {
                'identifier': ['hear1986'], 'filename': ['hear1986_hocr_searchtext.txt.gz'], 'meta_year': [1986],
                'meta_mediatype': ['texts'], 'meta_collection': ['us_congress'], 'meta_title': ['Home Audio Recording Act: Hearings']}}]}}
        if '/metadata/' in url:
            ident = url.rsplit('/', 1)[1]
            if ident == 'nothere':
                return {}
            return {'server': 'ia8.example', 'dir': f'/1/items/{ident}', 'files': [{'name': f'{ident}_jp2.zip'}],
                    'metadata': {'title': 'Home Audio Recording Act: Hearings', 'date': '1986-01-01', 'creator': ['Senate', 'x']}}
        if '/fulltext/inside.php' in url:
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)['q'][0]
            if q == '"Be it enacted"':
                return {'matches': opening}
            if q == '"one cent"':
                return {'matches': [par(13, 'a royalty of ' + hit('one cent') + ' for each minute')]}
            if q == '"never printed"':
                return {'matches': []}
            return {'matches': testimony}
        raise AssertionError(url)

    real = T._get_json
    T._get_json = fake
    T._ONCE.clear()
    try:
        rows = T.pages({'identifier': 'hear1986'}, '"S. 1739" "Home Audio Recording Act"', most=2, starts=ask)
        assert [(r['leaf'], r.get('start')) for r in rows] == [(11, '"Be it enacted"'), (37, None), (2, None)], rows
        assert rows[0]['key'] == 'iapage:hear1986/hear1986/11' and rows[0]['full'].endswith('/hear1986/page/leaf11.jpg')
        assert [r['leaf'] for r in T.pages({'identifier': 'hear1986'}, '"S. 1739"', most=2)] == [37, 2], 'no start words, no start page'
        cands, info = T.candidates('"S. 1739" "Home Audio Recording Act"', '1985', items=4, pages_per_item=2,
                                   left=lambda: 30.0, starts=ask)
        assert [c['title'] for c in cands] == [f'Home Audio Recording Act: Hearings (1986), scan page {n}' for n in (11, 37, 2)]
        assert cands[0]['content'].startswith('and for other purposes. 1 Be it enacted') and cands[0]['resolution'] == '2600x4200'
        assert info['volumes'] == [{'id': 'hear1986', 'title': 'Home Audio Recording Act: Hearings', 'year': 1986,
                                    'pages': 3, 'starts': 1}], info
        assert sum('/metadata/' in u for u in asked) == 1 and sum('inside.php' in u for u in asked) == 3, \
            'one run asks an address once, however many queries find the volume'
        about = T.volume('hear1986')
        assert (about['title'], about['year'], about['creator']) == ('Home Audio Recording Act: Hearings', 1986, 'Senate')
        run = T.leaf_run({'identifier': 'hear1986'}, [9, 10])
        assert [r['key'] for r in run] == ['iapage:hear1986/hear1986/9', 'iapage:hear1986/hear1986/10'] and run[0]['w'] == 0

        # the judge asks inside one volume
        close_active()
        doc = dict(SHOT, shot_id='t011_bill', subject={'entity': 'Printed S. 1739', 'entity_type': 'document', 'era': '1985'},
                   allowed_sources=['document_page'], doc_quote='Home Audio Recording Act')
        assert cli('shot.py', 'begin', '--shot', shot_file(doc))[0] == 0

        def inside(volume, queries=None, leaves=None):
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    S.look_inside(SS.load('t011_bill'), argparse.Namespace(inside=volume, queries=queries, leaves=leaves))
            except SystemExit as e:
                return int(e.code or 0), json.loads(out.getvalue())
            finally:
                SS.release()                 # the command lock: a command gives it back when its process ends
            raise AssertionError('look_inside must answer')

        rc, j = inside('hear1986', ['"Be it enacted"', '"one cent"'])
        assert rc == 0 and j['new_candidates'] == 2 and j['inside'] == 'hear1986' and j['year'] == 1986, j
        assert j['asked'] == [{'query': '"Be it enacted"', 'leaves': [11]}, {'query': '"one cent"', 'leaves': [13]}]
        assert j['next'] == 'image_thumbs.py'
        d = state_of('t011_bill')
        first = d['cands']['i01']
        assert first['key'] == 'iapage:hear1986/hear1986/11' and first['engine'] == 'archive.org text' and first['inside'] is True
        assert first['title'] == 'Home Audio Recording Act: Hearings (1986), scan page 11' and first['declared_w'] == 2600
        assert d['lanes']['image']['rounds_done'] == 0, 'looking inside a volume is no search round'
        rc, j = inside('i01', leaves='10-13')            # a candidate stands for its volume; leaves by number
        assert rc == 0 and j['leaves'] == [10, 11, 12, 13] and j['new_candidates'] == 2 and j['already_offered'] == 2, j
        assert state_of('t011_bill')['cands']['i03']['page_url'] == 'https://archive.org/details/hear1986/page/leaf10'
        rc, j = inside('hear1986', ['"never printed"'])
        assert rc == 0 and j['new_candidates'] == 0 and 'misread by OCR' in j['hint'], j
        rc, j = inside('hear1986', ['"Be it enacted"'])
        assert rc == 0 and j['new_candidates'] == 0 and j['already_offered'] == 1 and 'offered before' in j['next'], j
        assert inside('hear1986')[1]['error'] == 'inside_needs_words_or_leaves'
        assert inside('i77', ['"x y"'])[1]['error'] == 'unknown_volume', 'an unknown candidate is no volume'
        rc, j = inside('nothere', ['"x y"'])
        assert rc == 1 and j['error'] == 'unknown_volume' and j['volume'] == 'nothere', j
    finally:
        T._get_json = real
        T._ONCE.clear()
    rc, j = cli('search.py', '--lane', 'image', '--leaves', '3-5')
    assert rc == 1 and j['error'] == 'unknown_volume' and '--inside VOLUME' in j['hint'], j
    cli('shot.py', 'finish', '--force')


def test_doctor_tls_through_proxy():
    """A machine that reaches the internet only through HTTPS_PROXY: the TLS probe must open its stream the same way."""
    import base64
    import socket
    import threading
    import doctor as D
    seen = {}

    def serve(srv, status):
        conn, _addr = srv.accept()
        with conn:
            head = b''
            while b'\r\n\r\n' not in head:
                head += conn.recv(1024)
            seen['head'] = head.decode('latin-1')
            conn.sendall(f'HTTP/1.1 {status}\r\nVia: test\r\n\r\n'.encode())
            if status.startswith('200'):
                conn.sendall(b'echo:' + conn.recv(64))       # stands in for the far end of the tunnel

    names = ('HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy', 'NO_PROXY', 'no_proxy')
    keep = {k: os.environ.get(k) for k in names}
    try:
        for status in ('200 Connection established', '403 Forbidden'):
            srv = socket.socket()
            srv.bind(('127.0.0.1', 0))
            srv.listen(1)
            t = threading.Thread(target=serve, args=(srv, status), daemon=True)
            t.start()
            for k in names:
                os.environ.pop(k, None)
            os.environ['HTTPS_PROXY'] = f'http://user:pa%40ss@127.0.0.1:{srv.getsockname()[1]}'
            assert D.env_proxy('www.example.test')[:2] == ('127.0.0.1', srv.getsockname()[1])
            if status.startswith('200'):
                s, via = D.connect('www.example.test', 5)
                with s:
                    s.sendall(b'ping')
                    got = s.recv(64)
                assert via == 'proxy' and got == b'echo:ping', (via, got)
                assert seen['head'].startswith('CONNECT www.example.test:443 HTTP/1.1\r\n'), seen['head']
                assert 'Proxy-Authorization: Basic ' + base64.b64encode(b'user:pa@ss').decode() in seen['head'], seen['head']
            else:
                try:
                    D.connect('www.example.test', 5)
                    raise AssertionError('a refused CONNECT must not look like a connection')
                except OSError as e:
                    assert '403 Forbidden' in str(e), e
            t.join(5)
            srv.close()
        os.environ['HTTPS_PROXY'] = 'socks5://127.0.0.1:1080'
        try:
            D.env_proxy('www.example.test')
            raise AssertionError('a socks proxy is not probed')
        except RuntimeError as e:
            assert 'socks5 proxy' in str(e), e
        os.environ['NO_PROXY'] = 'www.example.test'
        assert D.env_proxy('www.example.test') is None
    finally:
        for k in names:
            os.environ.pop(k, None)
        for k, v in keep.items():
            if v is not None:
                os.environ[k] = v


def main():
    only = sys.argv[sys.argv.index('-k') + 1] if '-k' in sys.argv else ''
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith('test_') and callable(f) and only in n]
    failed = 0
    for name, fn in tests:
        t0 = time.monotonic()
        forget_youtube()
        try:
            note = fn()
            print(f'{"SKIP" if note else "PASS"}  {name}  ({time.monotonic() - t0:.1f}s)' + (f'  {note}' if note else ''))
        except Exception:  # noqa: BLE001
            failed += 1
            print(f'FAIL  {name}')
            traceback.print_exc()
    shutil.rmtree(TMP, ignore_errors=True)
    print(f'\n{len(tests) - failed}/{len(tests)} passed')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
