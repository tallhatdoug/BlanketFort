# How Blanketfort is built, and why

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

Every program has its own system user and talks to the others through Unix sockets. Nothing but nginx, SSH and the torrent port listens on the network.

| If this is taken over… | …it can reach | …and cannot reach |
|---|---|---|
| Web app (answers the internet) | Accounts, rooms, chat, film titles | Any network, film files, downloads, TLS and VPN keys. It cannot mark a film ready or choose which file an entry points to |
| Converter (opens untrusted files) | The downloads, one work folder | Everything else. It has no network, no sockets, and a filesystem that holds only `/usr` |
| Torrent client (talks to strangers) | The internet or VPN, the downloads | Private and cloud-metadata addresses, finished films, the database, the website |
| Worker (moves things along) | Downloads, finished films, download records | Any network, sessions, codes, the passphrase |

## The life of a torrent

1. **Link.** A magnet link is rebuilt from its hash, name and trackers. Parameters that would make the client fetch other addresses are dropped.
2. **File list.** The worker sorts the videos into films or episodes, and extras such as featurettes and bloopers (`app/contents.py`). A lone film goes ahead. If there is a real choice, the torrent is stopped until the host has picked, and only the picks and their own subtitles are ever requested. The page can only pick from the list the worker made. Samples, short advert clips and lesser copies of the same video are not on it, and neither is anything that is not a video. Scraps of other files can still arrive, because torrents are cut into pieces without regard for where files begin. They are never opened, and are deleted with the original. The download does not start if twice its size does not fit on the disk.
3. **Download.** Transmission checks every piece against the torrent's hashes. That proves you got what the torrent describes, not that it is safe or that it is a film.
4. **Look inside.** ffprobe opens the file in the sandbox, with a short list of allowed containers and decoders. Playlist formats, which can make ffmpeg open other files, are not on it. A program renamed to `.mkv` stops here.
5. **Rebuild.** ffmpeg writes a new MP4. Metadata, attachments, fonts, chapters and anything unusual in the original are left behind.
6. **Check the result.** The new file must be H.264 with AAC sound, as long as the original, and playable near both ends. The worker checks that the folder holds only plain files with expected names.
7. **Vet the subtitles.** The worker reads each one cue by cue and writes it out again. What survives is plain words with at most italics, bold and underline, inside the film's own length. Styles, positions, drawings, tags and adverts for sites do not. The menu entry is built from a list of known languages, never from the file's own name (`app/subtitles.py`).
8. **Delete the original.** Only the rebuilt film is ever served, under a title worked out from the release name (`app/titles.py`).

## Choices

**Debian, nginx, Postgres and Transmission** were your picks, and all four stay. Ubuntu 26.04 works too, because it is the default at many providers and has the same packages under the same names.

- **Transmission over qBittorrent.** It is smaller, and it can be controlled through a Unix socket instead of a web page, so there is no torrent web interface to attack. One catch: Debian 13's own version has an [open hole that lets any peer crash it](https://security-tracker.debian.org/tracker/source-package/transmission) (CVE-2026-149681, fixed in 4.1.5). Debian's backports have the fix, so the installer takes Transmission, and nothing else, from there. Ubuntu had [no fix](https://ubuntu.com/security/CVE-2026-149681) when this was written, and the installer says so. The flaw can stop the program, not take it over. systemd restarts it, caps its memory, and gives it nothing private to read.
- **Postgres over SQLite.** SQLite would cope with the load. Postgres earns its place because each program logs in as its own system user with its own permissions. There is no database password to leak.
- **No web framework.** Debian 13's aiohttp had [40 open security issues](https://security-tracker.debian.org/tracker/source-package/python-aiohttp) when this was written. nginx parses all HTTP and passes requests on as SCGI, a format simple enough to read in 20 lines. The app uses Python's standard library and Debian's Postgres driver.
- **One MP4 per film, not HLS.** A plain MP4 plays everywhere without a JavaScript player. The cost is that quality does not adapt to a slow connection.
- **systemd, not Docker.** systemd's sandboxing gives the same isolation. Everything comes from Debian's signed archive and is patched by `apt`, with no images to rebuild.
- **Server-sent events, not WebSockets,** for rooms. They are ordinary HTTP, they reconnect by themselves, and they need no extra protocol code.
- **HTTPS always.** Port 80 holds the one-time proofs that Let's Encrypt asks for and sends everything else on to HTTPS. If there is no certificate yet, the site uses a stand-in that browsers warn about, never plain HTTP. With a domain, browsers are also told to refuse plain HTTP for a year.
- **HTTPS without a domain.** Let's Encrypt has [issued certificates for bare IP addresses since January 2026](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability). They last six days and renew at half-life. [Certbot can request them from version 5.4](https://eff.org/deeplinks/2026/03/certbot-and-lets-encrypt-now-support-ip-address-certificates), but [Debian 13 has 4.0](https://tracker.debian.org/pkg/python-certbot). `app/tls.py` is a short stand-in built on certbot's own library. Debian's next release will not need it.
- **Asking the right name server.** Setup checks where a domain leads by asking the domain's own name servers (`app/domain.py`), as Let's Encrypt does. Everyone else's remember their last answer, often for an hour, and that includes "there is no such name". Someone who had just added the record would be told to wait for nothing.

## Where the time goes

Is Python too slow for this? It would be, if it ever touched a film. It decides who may do what and starts other programs. The heavy work is done in C, C++ and assembly by ffmpeg and x264, nginx, Transmission, and the kernel's own WireGuard and disk encryption. JavaScript runs only in people's browsers.

Measured on two cores, the same command given to ffmpeg by hand and through the whole converter:

| | By hand | Converter | Python's share of the processor time |
|---|---|---|---|
| 2 h 40 min of H.264 with surround sound | 129.2 s | 133.7 s | 0.02% |
| 1 minute of 1080p 10-bit HEVC | 35.8 s | 35.5 s | 0.02% |
| 10 seconds of 4K HDR | 14.6 s | 14.9 s | 0.02% |

The extra seconds in the first row are ffmpeg too: it checks the result, makes a poster and looks for quiet moments.

What does make a difference is how ffmpeg is used:

- **Not converting.** H.264 up to 20 Mbit/s keeps its picture and is only repackaged. A 3.9 GB film took 11 seconds, or a little over two minutes when its surround sound had to be turned into stereo.
- **The right order.** Turning HDR into ordinary colours is slow and used to happen at full 4K. Now the picture is made smaller first. It looks the same.
- **The right size.** Films are fitted into a 16:9 frame. Limiting only the height left widescreen 4K at 2592 by 1080, 1.8 times the pixels of 1920 by 800. Together with the point above, ten seconds of widescreen 4K HDR went from 25.6 to 10.9 seconds, in a file 40% smaller.
- **The right preset.** x264's `veryfast` is the sweet spot. On the HEVC clip above, the next slower one took 64% longer for no measurable gain in quality. The next faster one saved 19% of the time and made the file 57% larger.
- **Two lanes.** One film is converted at a time, because that already keeps every core busy. A second lane takes only films that need no converting, so they never wait behind one that does.
- **Cores.** Two were 1.8 times as fast as one.

Three ideas did not make it. A lookup table for the HDR colours was slower than the arithmetic. Reserving room for the MP4's index, instead of moving it to the front afterwards, saved under 3 seconds on that 3.9 GB film. ffmpeg's faster sound encoder would save most of a minute on a two-hour film, but [people have reported audible faults with it](https://trac.ffmpeg.org/ticket/8066).

## Rooms

**One link.** A room has a single eight-character code. It gives a seat as a viewer and nothing more. Every other right belongs to a seat, and the host hands it out on the page. A link that leaks can never control the film.

**Removing people.** Someone removed loses their seat, their messages and their vote. Clearing cookies would give them a new seat, so their network address cannot use that link again. The address is kept in the web app's memory only, never in the database or a log, and is forgotten when the link changes. Someone else on the same home connection who has not joined yet is turned away too, and is told to ask for a new link.

**Chat** is plain text all the way: the page builds it as text, never as HTML, and the content policy would block a script anyway. Links are not clickable, because in a room of strangers they are how people get tricked. Each person can send five messages quickly and then one every second and a half. The last 500 are kept in the database until the room closes.

**Names** cannot be borrowed. A second Ana becomes *Ana 2*, whatever the capitals or spaces, and the common look-alike letters from other alphabets do not get around it. Nobody can call themselves Host. The host and moderators carry a label that does not come from their name.

**Votes** live in memory, one per person, and end when a film is picked. A vote is the only time viewers see the library's titles, and it does not let them open anything.

## How rooms stay in sync

The server keeps one fact per room: the film was at this position at this moment, and is playing or paused. Each browser works out the server's clock from a few quick requests, then compares where its video is with where it should be. It ignores differences under 60 ms, changes speed by up to 10% for anything under a second, and jumps for more. Right after the host moves it is quicker to jump, because everyone expects one. The host's player follows the same rule as everyone else's.

**Intermissions** belong to that same fact, not to a timer. Next to the position, the server keeps a short list: at this point in the film, stand still for this long. The browser and the server run the same small calculation on it (`momentAt` in `static/sync.js`, `moment` in `app/rooms.py`, checked against the same cases in `tests/moments.json`). So an intermission begins and ends on every screen without anyone sending a signal. Nobody in charge has to be there, someone who joins in the middle sees the right countdown, and a restart of the server changes nothing. The reminders are worked out the same way, on each screen.

After a film is converted, ffmpeg looks for the longest silence within three minutes of the middle and of every full hour. An intermission planned for that spot moves there, so that it does not cut a sentence in half.

## TVs

An Apple TV or a Chromecast does not copy what is on the phone. The phone tells it an address, and the TV fetches the film from there by itself. Three things follow from that.

- **The address has to carry the permission,** because AirPlay [does not send cookies](https://optiview.dolby.com/docs/theoplayer/faq/what-are-the-limitations-of-AirPlay/). So each film has an address for each person. It is signed, and that person's rights are looked up whenever it is used. It stops working when they are removed or sign out, when the room closes, and within ten seconds of the room moving on to another film. Every screen uses such an address from the start. Changing to one when the TV takes over [failed on a real Apple TV](https://github.com/robinjoseph08/memento/pull/78) in another project.
- **A Chromecast plays it from inside a page of Google's.** The header that keeps other websites from using anything here (`Cross-Origin-Resource-Policy`) would stop that too, and [leave only the Cast logo on the screen](https://github.com/immich-app/immich/pull/33718). The app lifts it for the films themselves and for nothing else.
- **TVs are vague.** They say where they are about once a second, and take a while over every jump. So the page leaves a TV alone while it is within three seconds of the room, never changes its speed, and does not jump twice within eight seconds unless the host has.

The button uses what browsers have built in: [Remote Playback](https://www.w3.org/TR/remote-playback/) in Chrome, AirPlay in Safari. No code from Google or Apple is loaded.

## The VPN

WireGuard is created in the server's normal network and then moved into a separate one that has nothing else in it. The torrent client starts inside. There is no other route to fall back to, so this does not depend on a firewall rule being right. Name lookups go through the tunnel too, and the two ways the C library could step around it are closed. If a server goes quiet for three minutes, Blanketfort moves to the next closest one.

## What this does not protect against

- **Your hosting provider.** They can read a running server's memory, which includes the ephemeral mode's key. They can also see that you use a VPN, and everything your website sends.
- **A flaw in a viewer's video decoder.** For H.264 films the original picture data is passed through inside the new file. `ALWAYS_REENCODE=1` closes this at a cost in time.
- **A flaw in the Linux kernel** that lets a sandboxed program out. This is why it should not share a server with anything you care about.
- **A viewer who records or shares.** Anyone who can watch can save the file, or pass on the address their browser gets it from. That address stops working when their own access does, but a transfer that has already begun is not cut off.
- **A determined troll.** Someone removed can come back from another connection while they still have the link. Changing the link ends that.
- **Traces in swap,** if the server has it. The installer says so. `swapoff -a` turns it off.

## What was tested

**Every change is tested from start to finish on new virtual servers with Debian 13 and Ubuntu 26.04.** GitHub runs `tests/server/run.sh` for that. It sets the server up over SSH as someone who is not root, downloads two films from torrents, one of which has to be converted, and watches them in a room. It restarts the server, finds it empty, sets it up again to keep things, restarts, upgrades, and erases it without a trace.

Everything below was tried separately, mostly on Ubuntu 26.04. It is not repeated for every change.

| Tested | How |
|---|---|
| Setup | On a pristine server: `./deploy.sh` and three presses of Enter. Also from another machine over SSH, as root and as a sudo user, with a domain name, as an upgrade from the previous version with films and an open room, and again after an ephemeral restart |
| Domain names | Typed in several ways, with no record yet, the wrong address and a stray IPv6 record, each put right while setup was waiting. All the while, the ordinary resolver kept saying that the name did not exist. Moving a running site from one name to another, and back to the IP address |
| Erase and restart | `--destroy` left no files, users, services or rules behind. Persistent mode came back complete after a restart. Ephemeral mode came back empty, and the place on the raw disk where a film had been held only encrypted data |
| Torrents | Real downloads from a local tracker and seeder: magnet, `.torrent` file and web address |
| Choosing files | A film with extras, season packs, two seasons in folders, an 800-episode show, and hostile file lists. On a nearly full disk, on desktop and phone screens, from the command line, and with nobody there to answer |
| Kinds of files | 46, from XviD, DVD and phone videos to 4K HDR10, HLG, AV1 and VP9, with a dozen kinds of sound, on ffmpeg 8.0. The unit tests also ran on 6.1 and Debian's 7.1. Among them were interlaced and cut-off files, sound that goes on after the picture, and recordings that do not know their own length |
| Titles | 1,014 real release names from the test collection of [guessit](https://github.com/guessit-io/guessit). 842 gave the title it expects and, for films, the year. Most of the others are readable too, and differ in details such as keeping *Part III* or a second title |
| Subtitles | Inside the file and beside it, `.srt` and `.ass`, in UTF-8, UTF-16, Western and Cyrillic code pages, with adverts, watermarks, drawings and scripts in them |
| Hostile input | Renamed programs, noise, playlists, half files, path escapes, broken names, scripts as titles and chat messages |
| Sandboxes | A probe ran inside each one and tried networks, keys, files, sockets and SQL |
| Permissions | 176 requests as a stranger, library guest, viewer, moderator and removed person, including every action above their role, and every way to change or outlive the address of a film |
| Rooms | Up to six people at once on screens from phone to desktop size, usually within 0.15 s of each other, one of them on a slow link with 180 ms of delay. Chrome, WebKitGTK (Safari's engine) and a Firefox-based browser together chatted, voted, got promoted and stayed within 0.02 s |
| Intermissions | With the host gone and only viewers left, with someone joining in the middle, and with the whole server restarted during one. Afterwards everyone was back in step within 0.06 s, in Chrome, WebKitGTK and a Firefox-based browser. Every control was tried by the host or a moderator, on screens from 360 to 1,360 pixels wide |
| TVs | Only a pretend one, inside a browser: slow to jump and vague about where it is. It was found and lost, connected, paused, and moved by the host twice in a row. A page on another website, which is what a Chromecast is, played a film's address and could use nothing else. An address that ran out was replaced by itself |
| Load | 150 people in one room. Chat at ten messages a second reached everyone in about 10 ms and used 10% of one core. This measured the web app, not the video traffic |
| Failures | The website, database and web app were all restarted in the middle of a film. Everyone was back in step within seconds, with the chat intact |
| Database | PostgreSQL 17 and 18, with the Python driver in 3.2.6 and 3.3 |
| VPN | A stand-in for the Mullvad and IVPN services, with packet captures and counters. The tunnel was cut and its service killed in the middle of downloads, and the server was restarted. No download traffic left outside the tunnel |
| Certificates | Let's Encrypt's own test server, Pebble: IP address, domain and renewal. The live service accepted the request as well, but it could not reach the test server to finish |

**Not tested:** real Mullvad or IVPN accounts, a certificate from the live Let's Encrypt service, and real iPhones, Android phones, Apple TVs, Chromecasts and TV browsers. How the page behaves with a phone's own keyboard open was only simulated. The VPN requests follow the source code of [Mullvad's](https://github.com/mullvad/mullvadvpn-app) and [IVPN's](https://github.com/ivpn/desktop-app) own apps. If either has changed, a WireGuard file from the provider's website works without them.
