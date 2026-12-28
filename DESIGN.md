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
2. **File list.** The film and its subtitles are chosen. Samples, trailers, extras, short advert clips and lesser copies of the same video are left out, and so is everything that is not a video or subtitle. Scraps of the rest can still arrive, because torrents are cut into pieces without regard for where files begin, and because a magnet link has to start before its file list is known. They are never opened, and are deleted with the original. The download is refused if twice its size does not fit on the disk.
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
- **HTTPS without a domain.** Let's Encrypt has [issued certificates for bare IP addresses since January 2026](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability). They last six days and renew at half-life. [Certbot can request them from version 5.4](https://eff.org/deeplinks/2026/03/certbot-and-lets-encrypt-now-support-ip-address-certificates), but [Debian 13 has 4.0](https://tracker.debian.org/pkg/python-certbot). `app/tls.py` is a short stand-in built on certbot's own library. Debian's next release will not need it.

## Rooms

**One link.** A room has a single eight-character code. It gives a seat as a viewer and nothing more. Every other right belongs to a seat, and the host hands it out on the page. A link that leaks can never control the film.

**Removing people.** Someone removed loses their seat, their messages and their vote. Clearing cookies would give them a new seat, so their network address cannot use that link again. The address is kept in the web app's memory only, never in the database or a log, and is forgotten when the link changes. Someone else on the same home connection who has not joined yet is turned away too, and is told to ask for a new link.

**Chat** is plain text all the way: the page builds it as text, never as HTML, and the content policy would block a script anyway. Links are not clickable, because in a room of strangers they are how people get tricked. Each person can send five messages quickly and then one every second and a half. The last 500 are kept in the database until the room closes.

**Names** cannot be borrowed. A second Ana becomes *Ana 2*, whatever the capitals or spaces, and the common look-alike letters from other alphabets do not get around it. Nobody can call themselves Host. The host and moderators carry a label that does not come from their name.

**Votes** live in memory, one per person, and end when a film is picked. A vote is the only time viewers see the library's titles, and it does not let them open anything.

## How rooms stay in sync

The server keeps one fact per room: the film was at this position at this moment, and is playing or paused. Each browser works out the server's clock from a few quick requests, then compares where its video is with where it should be. It ignores differences under 60 ms, changes speed by up to 10% for anything under a second, and jumps for more. Right after the host moves it is quicker to jump, because everyone expects one. The host's player follows the same rule as everyone else's.

## The VPN

WireGuard is created in the server's normal network and then moved into a separate one that has nothing else in it. The torrent client starts inside. There is no other route to fall back to, so this does not depend on a firewall rule being right. Name lookups go through the tunnel too, and the two ways the C library could step around it are closed. If a server goes quiet for three minutes, Blanketfort moves to the next closest one.

## What this does not protect against

- **Your hosting provider.** They can read a running server's memory, which includes the ephemeral mode's key. They can also see that you use a VPN, and everything your website sends.
- **A flaw in a viewer's video decoder.** For H.264 films the original picture data is passed through inside the new file. `ALWAYS_REENCODE=1` closes this at a cost in time.
- **A flaw in the Linux kernel** that lets a sandboxed program out. This is why it should not share a server with anything you care about.
- **A viewer who records or shares.** Anyone who can watch can save the file.
- **A determined troll.** Someone removed can come back from another connection while they still have the link. Changing the link ends that.
- **Traces in swap,** if the server has it. The installer says so. `swapoff -a` turns it off.

## What was tested

The whole install was run on a virtual server with a real kernel, systemd and AppArmor, using **Ubuntu 26.04**. **Debian 13 itself has not been tried**, because its package servers could not be reached from the test machine. It has the same packages under the same names, in slightly older versions. The converter was tested with ffmpeg 6.1 and 8.0, which sit either side of Debian's 7.1.

| Tested | How |
|---|---|
| Setup | On a pristine server: `./deploy.sh` and three presses of Enter. Also from another machine over SSH, as root and as a sudo user, with a domain name, as an upgrade from the previous version with films and an open room, and again after an ephemeral restart |
| Erase and restart | `--destroy` left no files, users, services or rules behind. Persistent mode came back complete after a restart. Ephemeral mode came back empty, and the place on the raw disk where a film had been held only encrypted data |
| Torrents | Real downloads from a local tracker and seeder: magnet, `.torrent` file and web address |
| Titles | 1,014 real release names from the test collection of [guessit](https://github.com/guessit-io/guessit). 842 gave the title it expects and, for films, the year. Most of the others are readable too, and differ in details such as keeping *Part III* or a second title |
| Subtitles | Inside the file and beside it, `.srt` and `.ass`, in UTF-8, UTF-16, Western and Cyrillic code pages, with adverts, watermarks, drawings and scripts in them |
| Hostile input | Renamed programs, noise, playlists, half files, path escapes, broken names, scripts as titles and chat messages |
| Sandboxes | A probe ran inside each one and tried networks, keys, files, sockets and SQL |
| Room permissions | 75 requests as a stranger, viewer, moderator and removed person, including every action above their role |
| Rooms | Up to six people at once on screens from phone to desktop size, usually within 0.15 s of each other, one of them on a slow link with 180 ms of delay. Chrome, WebKitGTK (Safari's engine) and a Firefox-based browser together chatted, voted, got promoted and stayed within 0.02 s |
| Load | 150 people in one room. Chat at ten messages a second reached everyone in about 10 ms and used 10% of one core. This measured the web app, not the video traffic |
| Failures | The website, database and web app were all restarted in the middle of a film. Everyone was back in step within seconds, with the chat intact |
| VPN | A stand-in for the Mullvad and IVPN services, with packet captures. The tunnel was cut and its service killed in the middle of downloads, and the server was restarted. No download traffic left outside the tunnel |
| Certificates | Let's Encrypt's own test server, Pebble: IP address, domain and renewal |

**Not tested:** Debian 13, real Mullvad or IVPN accounts, the live Let's Encrypt service, and real iPhones, Android phones and TVs. How the page behaves with a phone's own keyboard open was only simulated. The VPN requests follow the source code of [Mullvad's](https://github.com/mullvad/mullvadvpn-app) and [IVPN's](https://github.com/ivpn/desktop-app) own apps. If either has changed, a WireGuard file from the provider's website works without them.
