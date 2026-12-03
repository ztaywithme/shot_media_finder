#!/usr/bin/env python3
"""Stand-in for yt-dlp in the offline tests. It never touches the network.

  -J            prints canned metadata (one 10-minute video with a 3x3 storyboard and English subtitles)
  -o TEMPLATE   writes a dummy file where a download would land
  a URL containing BLOCKED answers like YouTube's bot check
  $SMF_FAKE_CA  system | certifi | none: the only CA list that "trusts" the network; a call using another list fails
                the way yt-dlp does on a network that re-signs TLS (system = --compat-options no-certifi was passed)
  $SMF_FAKE_CLIENT  the only YouTube player client that is answered ("default" = none named; several with commas);
                others get the bot check. $SMF_FAKE_SMALL_CLIENT: a client that is answered with 360p only
  a URL containing NOEMBED cannot be read by the web_embedded client (an answer about the video, not a bot check)
  $SMF_FAKE_BROKEN  a player client that dies inside the extractor, as yt-dlp 2026.11.23 did with web_embedded on a
                Muse machine ("default" = the call that names no client, "*" = every client).
                $SMF_FAKE_BROKEN_WHY=429: it first warns that the watch page was answered with HTTP 429
  $SMF_FAKE_DL_REFUSED  a player client whose downloads get HTTP 429 while its metadata is answered ("default" as
                above); $SMF_FAKE_DL_OK_ROUTE: a piece of the -f selector that is downloaded all the same (m3u8)
  $SMF_FAKE_NEEDS_LOGIN  YouTube refuses every call without --cookies. With cookies the answer depends on a word in
                the cookie file: INVALIDLOGIN (yt-dlp says the cookies are no longer valid, then is refused),
                BOTCHECKED (refused all the same), RELOADPAGE ("The page needs to be reloaded"), NOFORMATS (no
                formats with a login), anything else: answered.
                A cookie file it is given is rewritten, as the real yt-dlp does.
  $SMF_FAKE_PAGE=dropped  the watch page cannot be fetched: every call that does not skip it (player_skip=webpage)
                warns about it first, as yt-dlp did on a Muse machine
  $SMF_FAKE_PAGE=agent  the watch page is cut off for yt-dlp's own User-Agent only, as on that machine: a call that
                names one of its own (--add-headers User-Agent:…) gets the page; another one warns as above, and
                without a login it is then refused by the bot check
  $SMF_FAKE_DL_NEEDS_LOGIN  a download without --cookies gets HTTP 403 for the video data; metadata is answered
  $SMF_FAKE_SLOW  seconds a call about a URL containing SLOW waits before it answers (longer than its caller does)
  $SMF_FAKE_PROXY  what a call that carries --proxy meets: ok (answered whatever the machine's own address gets),
                refused (the bot check there too), conn (the proxy lets the call down)
  $SMF_FAKE_NO_PLAYER  yt-dlp cannot learn YouTube's player script by itself: a call that would be answered and names
                no player (player_js_version) breaks the way yt-dlp 2026.11.23 did on a Muse machine
  $SMF_FAKE_PLAYER  the only player YouTube accepts: a call that names another one gets "The page needs to be reloaded"
Every call is appended to $SMF_FAKE_LOG as a JSON list of its arguments.
"""
import json
import os
import sys

argv = sys.argv[1:]
log = os.environ.get('SMF_FAKE_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as f:
        f.write(json.dumps(argv) + '\n')
if '--version' in argv:
    print('2099.01.01')
    sys.exit(0)
if '--load-info-json' in argv:                       # format selection from a saved answer
    print('137 | mp4 | 1920x1080 | avc1.640028 | https | 1080p')
    sys.exit(0)
url = argv[-1] if argv else ''
if os.environ.get('SMF_FAKE_SLOW') and 'SLOW' in url:
    import time
    time.sleep(float(os.environ['SMF_FAKE_SLOW']))
trusted = os.environ.get('SMF_FAKE_CA')
if trusted and trusted != ('system' if 'no-certifi' in argv else 'certifi'):
    sys.stderr.write(
        'ERROR: [youtube] x: Unable to download API page: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: '
        "self-signed certificate in certificate chain (_ssl.c:1000) (caused by CertificateVerifyError('[SSL: "
        "CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate in certificate chain "
        "(_ssl.c:1000)')); please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the "
        'appropriate issue template. Confirm you are on the latest version using  yt-dlp -U\n')
    sys.exit(1)
# a call that carries --proxy: answered like a machine YouTube does not refuse (ok), refused there too (refused),
# or let down by the proxy itself (conn)
proxied = os.environ.get('SMF_FAKE_PROXY') if '--proxy' in argv else None
if proxied == 'conn':
    sys.stderr.write('ERROR: [youtube] x: Unable to download API page: SOCKS5 proxy connection failed (caused by '
                     "ProxyError('Unable to connect to proxy'))\n")
    sys.exit(1)
only_client = os.environ.get('SMF_FAKE_CLIENT')
# --extractor-args youtube:player_client=…;player_skip=…  (the last one given wins, as in yt-dlp)
yt_args = dict(kv.split('=', 1) for kv in ([a[len('youtube:'):] for a in argv if a.startswith('youtube:')] or [''])[-1].split(';')
               if '=' in kv)
client = yt_args.get('player_client')
page_mode = os.environ.get('SMF_FAKE_PAGE')
own_agent = any(a.lower().startswith('user-agent:') for a in argv)
page_lost = ('webpage' not in yt_args.get('player_skip', '') and 'youtube' in argv[-1]
             and (page_mode == 'dropped' or (page_mode == 'agent' and not own_agent)))
if page_lost:
    # the watch page cannot be fetched from this machine; yt-dlp warns and goes on to the player requests
    sys.stderr.write("WARNING: [youtube] ('Unable to connect to proxy', RemoteDisconnected('Remote end closed connection "
                     "without response')). Retrying (1/1)...\n"
                     "WARNING: [youtube] x: Unable to download webpage: ('Unable to connect to proxy', "
                     "RemoteDisconnected('Remote end closed connection without response'))\n")
if 'NOEMBED' in url and client == 'web_embedded':
    sys.stderr.write('ERROR: [youtube] x: This video is unavailable\n')
    sys.exit(1)
broken = os.environ.get('SMF_FAKE_BROKEN')
# with a login yt-dlp adds web_embedded to its own clients, unless the call takes it out (default,-web_embedded)
asked = (client or 'default').split(',')
with_embedded = '--cookies' in argv and 'default' in asked and '-web_embedded' not in asked
if broken and (broken in ('*', client or 'default') or (broken == 'web_embedded' and with_embedded)) and 'youtube' in url:
    if os.environ.get('SMF_FAKE_BROKEN_WHY') == '429':    # what yt-dlp printed before it broke, on that Muse machine
        sys.stderr.write('WARNING: [youtube] x: Unable to download webpage: HTTP Error 429: Too Many Requests (caused by '
                         '<HTTPError 429: Too Many Requests>)\n'
                         "WARNING: [youtube] ('Unable to connect to proxy', RemoteDisconnected('Remote end closed "
                         "connection without response')). Retrying (1/3)...\n")
    sys.stderr.write("ERROR: [youtube] x: An extractor error has occurred. (caused by KeyError('INNERTUBE_CONTEXT')); "
                     'please report this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the '
                     'appropriate issue template. Confirm you are on the latest version using  yt-dlp -U\n')
    sys.exit(1)
BOT = "ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies for authentication.\n"
logged_in = False
cookie_file = argv[argv.index('--cookies') + 1] if '--cookies' in argv else None
if cookie_file:
    with open(cookie_file, encoding='utf-8') as f:
        jar = f.read()
    with open(cookie_file, 'a', encoding='utf-8') as f:    # yt-dlp writes the jar back when it ends
        f.write('# rewritten by yt-dlp\n')
if os.environ.get('SMF_FAKE_NEEDS_LOGIN') and 'youtube' in url and proxied != 'ok':
    if not cookie_file or 'BOTCHECKED' in jar:
        sys.stderr.write(BOT)
        sys.exit(1)
    if 'INVALIDLOGIN' in jar:                         # yt-dlp drops the login, goes on without it and is refused
        sys.stderr.write('WARNING: [youtube] The provided YouTube account cookies are no longer valid. They have likely '
                         'been rotated in the browser as a security measure.\n' + BOT)
        sys.exit(1)
    if 'RELOADPAGE' in jar:                           # a web client's answer to a session YouTube does not trust
        sys.stderr.write('WARNING: [youtube] x: tv_samsung client: sign in to confirm\n'
                         'ERROR: [youtube] x: The page needs to be reloaded.\n')
        sys.exit(1)
    if 'NOFORMATS' in jar:
        sys.stderr.write('ERROR: [youtube] x: No video formats found!; please report this issue on  '
                         'https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template.\n')
        sys.exit(1)
    logged_in = True
if proxied == 'ok':
    logged_in = True
if page_mode == 'agent' and page_lost and not cookie_file:    # without its page a call without a login is refused
    sys.stderr.write(BOT)
    sys.exit(1)
if 'BLOCKED' in url or (not logged_in and only_client and (client or 'default') not in only_client.split(',')):
    sys.stderr.write(BOT)
    sys.exit(1)
named_player = yt_args.get('player_js_version')
if 'youtube' in url:
    accepted = os.environ.get('SMF_FAKE_PLAYER')
    if named_player and accepted and named_player != accepted:       # an outdated signature timestamp
        sys.stderr.write('ERROR: [youtube] x: The page needs to be reloaded.\n')
        sys.exit(1)
    if not named_player and os.environ.get('SMF_FAKE_NO_PLAYER'):    # no page told yt-dlp where the player script is
        sys.stderr.write('WARNING: [youtube] x: n challenge solving failed: Some formats may be missing. Ensure you have '
                         'a supported JavaScript runtime and challenge solver script distribution installed.\n'
                         "ERROR: expected string or bytes-like object, got 'NoneType'\n")
        sys.exit(1)
if '-J' in argv:
    base = os.environ['SMF_FAKE_BASE']
    print(json.dumps({
        'id': 'GOODVIDEO01', 'title': '1983 hi-fi showroom tour', 'channel': 'Archive Films', 'upload_date': '20190304',
        'duration': 600, 'description': 'Original 16mm film of a hi-fi showroom, 1983. Cassette decks and receivers.',
        'chapters': [{'start_time': 0, 'title': 'Intro'}, {'start_time': 120, 'title': 'Showroom'}],
        'tags': ['hifi', '1983'], 'is_live': False,
        'formats': [
            {'format_id': 'sb0', 'columns': 3, 'rows': 3, 'width': 320, 'height': 180, 'fps': 0.2,
             'fragments': [{'url': f'{base}/sb/{n}'} for n in range(14)]},
            ({'format_id': '18', 'height': 360, 'vcodec': 'avc1.42001E'} if client and client == os.environ.get('SMF_FAKE_SMALL_CLIENT')
             else {'format_id': '137', 'height': 1080, 'vcodec': 'avc1.640028'}),
            {'format_id': '140', 'vcodec': 'none', 'acodec': 'mp4a'}],
        'subtitles': {'en': [{'ext': 'json3', 'url': f'{base}/subs.json'}, {'ext': 'vtt', 'url': f'{base}/subs.vtt'}]},
    }))
    sys.exit(0)
dl_refused = os.environ.get('SMF_FAKE_DL_REFUSED')
if dl_refused and dl_refused == (client or 'default') and '-o' in argv:
    selector = argv[argv.index('-f') + 1] if '-f' in argv else ''
    spared = os.environ.get('SMF_FAKE_DL_OK_ROUTE')
    if not (spared and spared in selector):
        sys.stderr.write('ERROR: unable to download video data: HTTP Error 429: Too Many Requests\n')
        sys.exit(1)
if os.environ.get('SMF_FAKE_DL_NEEDS_LOGIN') and '-o' in argv and not cookie_file and 'youtube' in url:
    sys.stderr.write('ERROR: unable to download video data: HTTP Error 403: Forbidden\n')
    sys.exit(1)
top = os.environ.get('SMF_FAKE_MAX_SECTION_H')        # section downloads above this height are refused
if top is not None and '--download-sections' in argv and '-f' in argv:
    import re
    asked = re.search(r'height<=(\d+)', argv[argv.index('-f') + 1])
    if asked and int(asked.group(1)) > int(top):
        sys.stderr.write('ERROR: unable to download video data: HTTP Error 403: Forbidden\n')
        sys.exit(1)
if '-o' in argv:
    out = argv[argv.index('-o') + 1].replace('%(ext)s', 'mp4')
    with open(out, 'wb') as f:
        f.write(b'\0' * 20000)
    sys.exit(0)
sys.exit(2)
