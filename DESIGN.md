# How Blanketfort works, and why

## The parts

```
 browsers ──HTTPS──▶ nginx ──socket──▶ web app ──socket──▶ Postgres
                       │                                      ▲
                       │ reads finished films                 │ socket
                       ▼                                      │
                    library/ ◀──moves── worker ───────────────┘
                                         │  │
                                  socket │  │ socket
                                         ▼  ▼
   internet ◀──(VPN)── Transmission      converter (ffmpeg)
                          │                 │
                          └──▶ incoming/ ───┘ reads, writes to work/
```

Every program has its own system user and talks to the others through Unix sockets. Only nginx, SSH and the torrent port listen on the network.

| If this is taken over… | …it can reach | …and cannot reach |
|---|---|---|
| Web app (answers the internet) | Accounts, rooms, chat, film titles | Any network, film files, downloads, TLS and VPN keys. It cannot mark a film ready or choose which file an entry points to |
| Converter (opens untrusted files) | The downloads, one work folder | Everything else. No network, no sockets, and a filesystem that holds only `/usr` |
| Torrent client (talks to strangers) | The internet or VPN, the downloads | Private and cloud-metadata addresses, finished films, the database, the website |
| Worker (moves things along) | Downloads, finished films, download records | Any network, sessions, codes |

## The life of a torrent

1. **Link.** Rebuilt from its hash, name and trackers. Parameters that make a client fetch other addresses are dropped.
2. **File list.** Videos are sorted into films, episodes and extras (`app/contents.py`). A lone film goes ahead. If there is a real choice, nothing is downloaded until the host has picked, and then only the picks and their subtitles are requested. Samples, adverts, lesser copies and everything that is not a video are never offered. Scraps of them can still arrive, because torrents are cut into pieces regardless of where files begin. They are deleted unopened. Nothing starts unless it fits on the disk, copies included.
3. **Download.** Transmission checks every piece against the torrent's hashes. That proves you got what the torrent describes, not that it is safe.
4. **Look inside.** ffprobe opens the file in the sandbox, with a short list of allowed containers and decoders. Playlists, which can make ffmpeg open other files, are not on it.
5. **Rebuild.** ffmpeg writes a new MP4. Metadata, attachments, fonts and chapters stay behind.
6. **Check.** The result must be H.264, as long as the original, and playable near both ends.
7. **Subtitles.** Read cue by cue and written out again as plain words, with italics, bold and underline at most. Styles, drawings, tags and adverts go. Menu names come from a list of languages, never from the file (`app/subtitles.py`).
8. **Delete the original,** as soon as its copy is ready. So a season needs little more than its own size, and a lone film twice its size. The page shows what is left after everything under way (`app/disk.py`). If the disk fills up all the same, conversions wait for space.

## Choices

- **Transmission.** It is small, and it is controlled through a Unix socket, so there is no torrent web page to attack. Debian 13's own version has an [open hole that lets any peer crash it](https://security-tracker.debian.org/tracker/source-package/transmission) (CVE-2026-149681), so Transmission, and nothing else, comes from Debian's backports. Ubuntu had [no fix](https://ubuntu.com/security/CVE-2026-149681) when this was written, and setup says so. The flaw can stop the program, not take it over, and systemd restarts it.
- **Postgres.** Each program logs in as its own system user with its own permissions. There is no database password to leak.
- **No web framework.** Debian 13's aiohttp had [40 open security issues](https://security-tracker.debian.org/tracker/source-package/python-aiohttp) when this was written. nginx parses all HTTP and hands requests on as SCGI, which takes 20 lines to read.
- **One MP4 per film, not HLS.** It plays everywhere without a JavaScript player. The price is that quality does not adapt to a slow connection.
- **systemd, not Docker.** The same isolation, with everything from the system's signed archive and patched by `apt`.
- **Server-sent events, not WebSockets.** They are ordinary HTTP and reconnect by themselves.
- **HTTPS always.** Port 80 holds the proofs Let's Encrypt asks for and redirects everything else. Until there is a certificate, the site uses a stand-in that browsers warn about, never plain HTTP.
- **HTTPS without a domain.** Let's Encrypt has [issued certificates for IP addresses since January 2026](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability). [Certbot can request them from version 5.4](https://eff.org/deeplinks/2026/03/certbot-and-lets-encrypt-now-support-ip-address-certificates), but [Debian 13 has 4.0](https://tracker.debian.org/pkg/python-certbot), so `app/tls.py` does it with certbot's own library. They last six days and renew at half-life.
- **Asking the right name server.** Setup asks a domain's own name servers where it leads, as Let's Encrypt does (`app/domain.py`). Others remember "there is no such name", often for an hour, even when you have just added the record.

## Is Python too slow?

It would be, if it ever touched a film. It decides who may do what and starts other programs. The heavy work is done by ffmpeg, x264, nginx, Transmission and the kernel. On two cores:

| | ffmpeg by hand | Blanketfort | Python's share |
|---|---|---|---|
| 2 h 40 min of H.264 with surround sound | 129.2 s | 133.7 s | 0.02% |
| 1 minute of 1080p 10-bit HEVC | 35.8 s | 35.5 s | 0.02% |
| 10 seconds of 4K HDR | 14.6 s | 14.9 s | 0.02% |

What does matter is how ffmpeg is used:

- **Not converting.** H.264 up to 20 Mbit/s is only repackaged. A 3.9 GB film took 11 seconds, or two minutes when its surround sound had to become stereo.
- **Smaller first, colours second.** HDR becomes ordinary colour after the picture has been made smaller, not at full 4K. Together with a tighter frame, that took ten seconds of widescreen 4K HDR from 25.6 to 10.9 seconds.
- **x264's `veryfast`.** The next slower preset took 64% longer for no measurable gain. The next faster one saved 19% and made the file 57% larger.
- **Two lanes.** One film is converted at a time, because that already keeps every core busy. A second lane takes films that need no converting, so they never wait.
- **Cores.** Two were 1.8 times as fast as one.

## Who may do what

| | Guest | Moderator | Co-host | Host |
|---|---|---|---|---|
| Watch, chat, vote | ✓ | ✓ | ✓ | ✓ |
| Play, pause, pick what is on, remove guests | | ✓ | ✓ | ✓ |
| Add and remove titles, open rooms, make moderators | | | ✓ | ✓ |
| Make co-hosts, let people into the library, everything else | | | | ✓ |

- **One box for every code.** Its length says what it is for: 8 characters for a room, 12 for the library, 16 for a co-host, 20 for the host. Ten wrong ones, and that connection waits a quarter of an hour. Of the host's code only a slow hash is kept.
- **A code never carries more than it must.** A room's gives a seat as a guest. Whoever runs things is chosen on the page, so a leaked link can never control the film. A co-host's link works once.
- **Everyone looks after those below them,** and nobody can raise anyone to their own level. A moderator is one in that room. A co-host is one everywhere, but only sees the rooms they are in. Whoever is removed from a room is no co-host any more either.

## Shows

Which show, season and episode something is comes from its title: `S01E02`, a date, or a number that several titles share (`app/titles.py`). What a file's own name leaves out, its folders add when it arrives. Nothing else is stored, so a new title is all it takes to move an episode, or to put two spellings of a show together. After an update, titles that nobody has changed get the names that the new version gives (`app/names.py`).

## Rooms

- **What comes next** is settled by the server: the leader of the vote, or else the next or a random episode. It starts after a countdown that anyone in charge can stop, and only if somebody is there. In a tie, whoever got there first is ahead.
- **Removing someone** takes their seat, their messages and their vote, and bars their network address from that link until the link changes. The address is only kept in memory. Others in the same home who have not joined yet are turned away too.
- **Chat** is built as text, never as HTML. Links are not clickable, because in a room of strangers they are how people get tricked. The last 500 messages are kept until the room closes.
- **A message is said once,** in the same order for everyone. The page gives each one a key and shows it in grey until it is there. If no answer comes, it sends it again, and the server knows it by its key.
- **A phone's keyboard moves nothing but the messages.** Safari does not make the page smaller when its keyboard comes. It pushes the page up, film and all, and lets it drop back later. So the room shrinks to what will be left the moment someone taps the field, by as much as last time, and the field is in sight before Safari looks for it. Sending keeps the keyboard up (`static/keyboard.js`).
- **The player obeys whatever else happens.** What is shown and what is played are kept apart, so a mistake in one cannot leave a film running with nobody at the controls. Play starts the film within the press itself, for browsers that allow nothing else. With `?see` in its address the page says what it sees.
- **Names** cannot be borrowed. A second Ana becomes *Ana 2*, look-alike letters included, and nobody can call themselves Host.
- **Votes** live in memory, one per person, and are used up when their title goes on. A vote is the only time guests of a room see the library's titles.

## Staying in sync

The server keeps one fact per room: the film was here at this moment, and is playing or paused. Each browser works out the server's clock and compares. Under 60 ms it does nothing, under a second it plays 5 or 10% faster or slower until it fits, and beyond that it jumps. Some browsers lose a moment with every change of speed, WebKit on Linux the most. One that is thrown off by that may stay up to 0.4 seconds off. The host's player follows the same rules.

- **The clock** comes from round trips to the server. An answer can be wrong by half its trip, plus what two clocks drift apart afterwards, and the one with the least doubt is kept. On a line that is full of film, answers queue behind it, so a quick one from minutes ago says more than a slow one from just now.
- **A jump aims ahead of the room,** at where the room will be by the time this device can play again, and the film waits there until the room arrives. So everyone starts on the same frame after the host moves the film, whatever their line. How long a jump takes is learned as it goes.
- **A line slower than the film** runs dry again and again. Every time that happens soon after catching up, the next jump loads more before going on, up to ten seconds. With 6 Mbit/s for a film that needs 8, that is ten seconds of *Loading* and twenty of film, instead of a stop every three seconds. The person is told once what the film needs. Nothing else can be done for them with one file per film.

**Intermissions** are part of that fact, not a timer: at this point in the film, stand still for this long. Browser and server do the same sums (`static/sync.js`, `app/rooms.py`), so a break begins and ends everywhere without a signal, even when the host has left or the server restarts. ffmpeg finds the longest silence near the middle and near every full hour, and the break moves there.

## Two connections, not one

A browser puts everything that carries the login cookie on one HTTP/2 connection, for all its tabs together, and only takes in so much on it at a time. Film that has arrived but is not needed yet counts against that. So a film could keep a chat message or a pause waiting: for seconds on an ordinary line, and with several tabs and a paused film, until somebody pressed play.

- **News from a room and the clock come without the cookie,** because browsers [keep those requests on a connection of their own](https://fetch.spec.whatwg.org/#connections). The address says who is asking, as a film's does. It is good for a day or so, only for reading, and only for that room (`static/live.js`).
- **One tab has the film.** The one opened last gets it, and when it closes, the one before carries on (`static/onetab.js`).
- **Less film waits in the kernel.** Setup limits how much is handed over ahead of time (`tcp_notsent_lowat`), so that pages do not queue behind it. Full speed stays the same.
- **Less film waits on the way.** Linux fills every buffer between here and the viewer until something is lost (CUBIC). On a phone network those hold seconds of data, and a pause sits behind them: 2 seconds on a full line. Setup switches to BBR, which sends as fast as data really arrives: 0.07 seconds.

With an 8 Mbit/s film on a 12 Mbit/s line, a pause arrives after 0.03 seconds instead of 2.4, and someone who opens a second tab is in the room after 2 seconds instead of 30.

## Phones on the move

A speed test opens many connections to a server nearby. A film is one connection to a server that may be far away, and that is another matter.

| An 8 Mbit/s film for 100 seconds, on a line that tests at 44 Mbit/s | CUBIC, Linux's default | BBR |
|---|---|---|
| 1 packet in 1000 lost, server 120 ms away | stood still for 64 s, in 26 stops | 0.4 s |
| 1 in 200 lost | stood still for 89 s | 1 s |
| no signal for 3 s, every 20 s | fine | fine |
| between 3 and 44 Mbit/s, back and forth | fine | fine |

CUBIC takes every lost packet for a full line and halves its speed. A moving phone loses packets for other reasons. BBR is in every Debian and Ubuntu kernel, and setup turns it on (`net.ipv4.tcp_congestion_control`). Gaps are covered by what browsers load ahead: Chrome about 20 seconds, Firefox 45, and nothing at all before someone has joined. In a paused room that is 23 MB for this film, once.

What no setting helps is a line that brings less than the film needs, all the time. The library says what each title needs. `tests/` has no mobile network in it: these figures are from a line emulated packet by packet, with Chrome, Firefox and WebKitGTK. An iPhone was not among them.

## TVs

The phone only tells an Apple TV or Chromecast an address. The TV fetches the film from there by itself.

- **The address carries the permission,** because AirPlay [does not send cookies](https://optiview.dolby.com/docs/theoplayer/faq/what-are-the-limitations-of-AirPlay/). Each person has their own address for each film. It is signed, their rights are looked up every time it is used, and it dies when they are removed, sign out, or the room moves on. Every screen uses one from the start, because changing to one when the TV takes over [failed on a real Apple TV](https://github.com/robinjoseph08/memento/pull/78) in another project.
- **A Chromecast plays it from inside a page of Google's.** The header that keeps other websites out (`Cross-Origin-Resource-Policy`) would [leave only the Cast logo on the screen](https://github.com/immich-app/immich/pull/33718), so it is lifted for films, and for nothing else.
- **TVs are vague** about where they are and slow to jump. So the page leaves one alone while it is within three seconds of the room.

The button uses what browsers have built in: [Remote Playback](https://www.w3.org/TR/remote-playback/) in Chrome, AirPlay in Safari. No code from Google or Apple is loaded.

## The VPN

WireGuard is created in the server's normal network, then moved into a separate one that has nothing else in it. The torrent client starts inside. There is no other route to fall back to, so no firewall rule has to be right. Name lookups use the tunnel too. If a VPN server goes quiet for three minutes, the next closest one takes over.

## What this does not protect against

- **Your hosting provider.** They can read a running server's memory, including the key of an ephemeral one. They can see that you use a VPN, and what your website sends.
- **A flaw in a viewer's video decoder.** H.264 films keep their original picture data. `ALWAYS_REENCODE=1` closes this, at a cost in time.
- **A flaw in the Linux kernel** that lets a sandboxed program out. Do not share this server with anything you care about.
- **A viewer who records or shares.** Whoever can watch can save the film, or pass on their address for it. That address dies with their access, but a transfer that has begun is not cut off.
- **A determined troll.** Someone removed can come back from another connection until you change the link.
- **Traces in swap,** if the server has it. Setup says so. `swapoff -a` turns it off.

## What was tested

**Every change is tested on new Debian 13 and Ubuntu 26.04 servers.** GitHub runs `tests/server/run.sh`: set up an earlier version, download two films and a show, convert one, watch in a room, put this version over it, let one episode follow another, restart, set up again to keep things, restart, erase. A third server starts as Debian 12 with a half-finished install, and is upgraded to 13 first.

These were tried separately, mostly on Ubuntu:

| Tested | How |
|---|---|
| Setup | Three presses of Enter. Over SSH, as root and as a sudo user. A domain with no record, a wrong one, or one too many. A VPN account mistyped, abandoned halfway and tried again. An upgrade with films and an open room |
| Erase and restart | No files, users, services or rules left behind. On the raw disk of an ephemeral server, only encrypted data |
| Torrents | Magnet links, files and web addresses. Films with extras, season packs, an 800-episode show, hostile file lists, a disk that is nearly full or fills up halfway |
| Library | 1,200 episodes and films, on a computer and a phone |
| Kinds of files | 46, from XviD, DVD and phone videos to 4K HDR10, HLG, AV1 and VP9. Interlaced, cut off, without a length |
| Titles | 1,014 real release names from the tests of [guessit](https://github.com/guessit-io/guessit). 852 came out exactly as it expects, most of the others readable |
| Subtitles | Inside the file and beside it, in four kinds of encoding, with adverts, drawings and scripts in them |
| Hostile input | Renamed programs, noise, playlists, half files, path escapes, scripts as titles and chat messages |
| Sandboxes | A probe inside each one tried networks, keys, files, sockets and SQL |
| Permissions | On every change, six people from stranger to host try 43 things each (`tests/server/permissions.py`). By hand, 300 odder requests |
| Playing on | Votes and episodes that start with nobody in charge, everyone within 20 ms of each other |
| Rooms | Six people on phone to desktop screens, usually within 0.15 s of each other, one on a slow link. Chrome, WebKitGTK (Safari's engine) and a Firefox-based browser together. 150 people in one room with a busy chat, for 10% of one core |
| Several tabs | Two of one person in each of those browsers, up to four in Chrome. On a 12 Mbit/s line, offline, with answers lost, buttons pressed twice, the web app restarted, a line gone dead. Every message arrived once |
| Strict browsers | Firefox set up like Mullvad Browser: fingerprinting resistance, private windows, no JIT, no SVG, and films that only start from a press. Not Mullvad Browser itself, and not with NoScript |
| Phone keyboards | With a pretend keyboard in Chrome and in `tests/keyboard.test.mjs`. No real iPhone |
| Poor lines | Packets lost, gaps, swings and too little speed, emulated packet by packet, in those three browsers. `tests/sync.test.mjs` runs the same lines against a model of a video |
| Failures | Website, database, web app and the whole server restarted in the middle of a film or an intermission |
| TVs | Only a pretend one, inside a browser |
| VPN | A stand-in for Mullvad and IVPN, with packet counters. The tunnel was cut and its service killed during downloads. Nothing left outside it |
| Certificates | Let's Encrypt's own test server, for an IP address, a domain, a move between them, and a renewal |

**One real evening:** a rented server with Debian 13, its own domain, IVPN and a few devices.

**Not tested yet:** a real Mullvad account, Apple TVs, Chromecasts and TV browsers. The Mullvad requests follow the source code of [its own app](https://github.com/mullvad/mullvadvpn-app). If that has changed, a WireGuard file from their website works without them.
