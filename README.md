# Blanketfort

A cinema on a server you can throw away. Paste a torrent link, send your friends one link, and watch together in sync, with a chat beside the picture. Your own computer never touches the files.

![A film on the left, the chat on the right, and a countdown to the intermission](docs/room.jpg)

## Start

**1. Rent a server.** Debian 13 or Ubuntu 26.04, at least 2 GB of memory, and disk space for twice your biggest film. Pick a virtual server (KVM), not a container. Only Debian 12 on offer? Take it: setup asks to upgrade it to 13, restarts, and you run it again.

**2. Sign in to it and paste this:**

```
curl -L https://github.com/tallhatdoug/BlanketFort/archive/main.tar.gz | tar xz
./BlanketFort-main/deploy.sh
```

It asks three things. Not sure? Press Enter.

| It asks | Enter means | Or type |
|---|---|---|
| Domain name | Use the server's IP address | Yours. If it does not lead here yet, you see which DNS record to add |
| Erase everything on restart? | Yes, gone for good | `n` to keep films and settings |
| VPN for downloads | None | `ivpn` or `mullvad`. Your account number is used once and not kept |

**3. Open the address it prints** and paste the host code.

## Use

- **Add something.** Paste a magnet link. If it holds several videos, tick the ones you want. A show is one line, with its seasons and episodes folded inside.
- **Watch together.** Click a title, *Watch together*, *Copy invite link*, and send it. Friends type a name and they are in, on phones too. Nobody installs anything.
- **On a TV.** *TV* appears next to *Full screen* when Safari finds an Apple TV or Chrome finds a Chromecast. Or open the site in the TV's own browser and type the code shown under *People*.
- **Share the work.** Under *People*, make someone a moderator, who runs the room, or a co-host, who can also add and remove titles and open rooms.
- **Vote.** *Let everyone vote*. Whatever has votes moves to the top, and the leader starts by itself when the current one ends.
- **Binge.** After an episode comes the next one, a random one or nothing. You choose under *Library*.
- **Take a break.** *Intermission* pauses for everyone, now, halfway or every hour, and goes on by itself.
- **Done?** Run `sudo fort destroy`, then delete the server so it stops costing money.

<img src="docs/phone.jpg" width="420" alt="The room on a phone: film on top, chat below, and the list of people">

## Cheatsheet

Type these on the server. Signed in as root? Leave out `sudo`. Part of a title is enough, and so is the name of a show.

```
LIBRARY
sudo fort add 'magnet:?…'             add something (--wait shows the progress)
sudo fort list                        what is ready and what is on its way
sudo fort list lantern                the episodes of a show
sudo fort choose lantern              pick from a torrent with several videos
sudo fort rename bunny 'Big Bunny'    change a title, or the name of a show
sudo fort remove bunny                delete a title or a show, or stop a download
sudo fort link bunny                  raw stream link for VLC or mpv, good for 12 hours

FRIENDS
sudo fort room bunny                  open a room and print its link
sudo fort rooms                       open rooms and their links
sudo fort close bunny                 close a room
sudo fort invite                      link to browse the whole library
sudo fort invite --cohost             link that makes one person a co-host
sudo fort public on                   no code needed at all (off: needed again)

SERVER
sudo fort status                      is everything running?
sudo fort hostcode                    new host code for you
sudo fort domain cinema.example.org   use your own domain name
sudo fort vpn setup ivpn              or mullvad, or a WireGuard file
sudo fort vpn status                  is it up, and which address do others see?
sudo fort vpn switch                  try another VPN server
sudo fort vpn off                     download without it
sudo fort logs                        what is going on (Ctrl+C stops)
sudo fort destroy                     erase everything
```

In a room: `Space` pauses, arrows skip, `F` full screen, `M` mute, `C` hides the chat.

## Trouble?

| You see | Try |
|---|---|
| A certificate warning | Open ports 80 and 443 at your provider. With a domain, check that it leads here. Then `sudo systemctl start blanketfort-tls` |
| *Looking for people who share this*, forever | Nobody is sharing that torrent now. Take another one |
| *Making it playable* takes hours | Look for a version that says x264 or H.264, or rent more cores |
| *Waiting for disk space* | Remove something. It goes on by itself |
| The film stops to load for one person | Their connection brings less than that title needs. Click the title in the library to see how much that is. A version of 3 to 5 GB per two hours suits most phones |
| One browser does something odd in a room | Put `?see` after `/room` in its address, as in `/room?see#…`. The page then says what it sees. A picture of that explains more than a description |
| Everything is gone after a restart | That is the default. Set it up again and answer `n` to the second question |
| Someone you removed is back | *People*, *Change the link* |
| A new version is out | Repeat step 2, or run `git pull && ./deploy.sh`. The library, rooms and settings stay, as long as you do not restart an ephemeral server |
| Something else | `sudo fort status`, then `sudo fort logs` |

---

## For the nerds

[DESIGN.md](DESIGN.md) has all of it: how it is built, what it does not protect against, and what was tested. Not tested yet: a real Mullvad account and real TVs. The short version:

- **Parts.** nginx, Postgres, Transmission and ffmpeg from the system's own archive, each in its own sandbox. Security updates install themselves. HTTPS only, with or without a domain.
- **Ephemeral or persistent.** By default everything sits on an encrypted disk whose key exists only in memory, so a restart or `destroy` makes it unreadable. Persistent mode uses ordinary files.
- **Speed.** H.264 up to 20 Mbit/s is only repackaged, in minutes. Anything else is converted. On two cores a two-hour film takes a little over an hour from 1080p HEVC, and two to three from 4K HDR. Twice the cores, nearly twice as fast.
- **Bandwidth.** Each viewer needs the film's full bitrate, often 4 to 10 Mbit/s, all the time. A speed test says less than it seems: it uses many connections, a film one. Setup switches the server to BBR, which keeps that one fast when a phone on the move loses packets.
- **Not supported.** Archives, disc images, picture subtitles, ProRes, and films with only Dolby Vision colours.
- **VPN.** Only downloads use it. The torrent client sits in a network whose only exit is the tunnel, so no tunnel means no traffic. Neither Mullvad nor IVPN offers port forwarding any more, so expect fewer peers. IVPN's US servers are left out, [as IVPN asks](https://www.ivpn.net/knowledgebase/general/do-you-allow-p2p-or-bittorrent-or-torrents-downloading/). `destroy` gives the device slot back. For Mullvad it asks for your number again.

**From your own computer.** `--yes` asks nothing, `--help` lists every option.

```
git clone https://github.com/tallhatdoug/BlanketFort && cd BlanketFort
./deploy.sh root@203.0.113.7
./deploy.sh root@203.0.113.7 --destroy
```

**Settings** are in `/etc/blanketfort/blanketfort.conf`. Afterwards: `sudo systemctl restart blanketfort-worker`

| Setting | Default | Meaning |
|---|---|---|
| `MAX_HEIGHT` | `1080` | Converted films fit a 16:9 screen of this height |
| `MAX_COPY_MBPS` | `20` | H.264 above this bitrate is converted too, so viewers can keep up |
| `ALWAYS_REENCODE` | `0` | `1` redraws every picture, so no original video data reaches a viewer. Slow |
| `AUDIO_LANG` | | Preferred language of the sound, for example `eng` |
| `ACTIVE_DOWNLOADS` | `3` | Downloads at the same time |

**Tests**

```
python3 -m unittest discover tests     some need ffmpeg and python3-psycopg
node --test tests/*.mjs
tests/server/run.sh debian13           empty virtual machine, from setup to a film
```

## Licence

Free, unless you make money with it: [PolyForm Noncommercial 1.0.0](LICENSE.md). For commercial use, open an issue and ask first. By sending in a change, you agree that it may be offered under both licences.

Fonts: League Gothic and Atkinson Hyperlegible Next, SIL Open Font License. Pictures: *Big Buck Bunny*, © 2008 Blender Foundation, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
