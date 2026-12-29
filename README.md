# Blanketfort

A cinema on a server you can throw away. Paste a torrent link and it downloads the film, checks it, makes it playable and puts it on a page. Watch it alone in any browser, or send friends one link and watch together, with a chat beside the film and a vote on what comes next.

Your own computer never touches the downloaded files. The server that does can be erased with one command.

![A film on the left, the chat on the right, and a countdown to the intermission](docs/room.jpg)

> **This is new.** Every change is tested on empty Debian 13 and Ubuntu 26.04 servers, from setup to a film on the screen. Real VPN accounts and real TVs have not been tried yet. [What was tested](DESIGN.md#what-was-tested)

## Set it up

**1. Rent a server.** Any VPS will do. Pick **Debian 13** or **Ubuntu 26.04**, at least 2 GB of memory, and disk space for twice your largest film. It should be a full virtual server (KVM), not a container, with ports 80 and 443 open. If you rent by the hour, [take more cores](#what-plays-and-how-soon).

**2. Run `deploy.sh` on it.** Sign in to the server and paste this. It asks three questions, and pressing Enter three times is fine:

```
mkdir blanketfort && curl -L https://github.com/tallhatdoug/BlanketFort/archive/main.tar.gz | tar xz -C blanketfort --strip-components 1
./blanketfort/deploy.sh
```

**3. Open the address it prints** and type the passphrase next to it. Paste a magnet link, and watch over HTTPS when it is ready.

To erase everything: `sudo fort destroy`, then delete the server at your provider so it stops costing money.

### With your own domain name, or without

You do not need a domain name. If you have one, type it at the first question. Setup looks up where the name leads. If that is not the server yet, it tells you exactly which record to add, and checks again when you press Enter. To switch later: `sudo fort domain cinema.example.org`.

Either way the site is HTTPS only, with a free certificate from Let's Encrypt that renews by itself. Plain HTTP requests are sent on to HTTPS and never get anything else.

### From your own computer

Step 2 also works without signing in to the server first:

```
git clone https://github.com/tallhatdoug/BlanketFort && cd BlanketFort
./deploy.sh root@203.0.113.7
```

`./deploy.sh root@203.0.113.7 --destroy` erases it again. `--yes` skips the questions, and `./deploy.sh --help` lists every option.

### Ephemeral or persistent

|  | Ephemeral (default) | Persistent |
|---|---|---|
| After a restart | Everything is gone, for good | Everything comes back |
| Storage | Encrypted disk. The key exists only in memory | Ordinary files |
| After `--destroy` | Unreadable, because the key no longer exists | Deleted, but not overwritten |

## Add films

Sign in with the passphrase, paste a magnet link or a `.torrent` address, or drop a `.torrent` file on the page. The title goes up at once. Its letters fill in as the film downloads, then the line under it fills in while the film is made playable.

![A season with its extras, each with a box to tick](docs/choose.png)

- **You choose what to get.** A torrent with a single film starts by itself. If there is more in it, such as episodes, featurettes or bloopers, nothing is downloaded until you have picked from the list. Films and episodes start out ticked, extras do not.
- **Names are cleaned up.** `www.Site.com - The.Long.Day.1998.1080p.BluRay.x264-GRP` becomes *The Long Day (1998)*. Rename anything that comes out wrong.
- **Nothing else comes along.** Text files, pictures, programs, samples and adverts are skipped, and any scraps of them are deleted unopened. If a torrent has several copies of the same video, the largest wins.
- **Subtitles are vetted.** Text subtitles are kept, whether they are inside the file or next to it. Each is reduced to plain words and timings, adverts are taken out, and the menu shows the language instead of a file name. Picture-based subtitles (from Blu-ray and DVD) are not supported.

## Watch together

Choose *Open a room*, or *Watch together* under a film, and send people the link. There is one link for everyone. They type a name and they are in.

|  | Host | Moderator | Viewer |
|---|---|---|---|
| Watch in sync, chat, vote, own volume and subtitles | yes | yes | yes |
| Play, pause, skip, choose the film, start a vote, plan intermissions | yes | yes | no |
| Remove viewers and their messages | yes | yes | no |
| Choose moderators, change the link, close the room | yes | no | no |

- **Moderators.** Open *People*, or click a name in the chat, and choose *Make moderator*.
- **Voting.** *Let everyone vote* puts the library to a vote, for the first film or the next one. Viewers can see your film titles while a vote is open, but they can only watch what the room is showing.
- **Intermissions.** Open *Intermission* above the chat, choose how long, and then *Halfway*, *Every hour*, *In 5 min* or *Now*. *Halfway* and *Every hour* also count for the films after this one, if they last an hour or more. Everyone sees the countdown and gets a reminder five minutes and one minute before. The film stops and goes on by itself, even if the host and the moderators have gone to bed. It looks for a quiet moment near the mark, so that it does not cut a sentence in half. Pressing play ends it early.

  ![The word Intermission and a countdown over the film](docs/intermission.jpg)

- **Chat.** It lasts as long as the room, and is deleted with it. Links in messages are plain text and cannot be clicked.
- **Removing someone** also stops their connection from coming back through the same link. If they return from another one, choose *Change the link*. Everyone already inside can stay.
- **Keys.** Space pauses, arrows skip, `F` is full screen, `M` mutes, `C` hides the chat.

### On a phone

Open the link in the phone's own browser. There is nothing to install. Upright, the film is on top and the chat below it.

![The room on a phone: film on top, chat below, and the list of people with the address for a TV](docs/phone.jpg)

### On a TV

- **Apple TV, AirPlay and Chromecast.** When there is one on your network, *TV* appears next to *Full screen*. Safari finds Apple TVs and other AirPlay screens, Chrome finds Chromecasts. Your phone or computer becomes the remote control. It keeps the TV in step with the room, give or take three seconds, and still has the chat. Subtitles stay behind on the phone. If you need them on the TV, mirror the phone's whole screen instead.
- **A TV or console with a web browser** can join by itself. Open the address on it and type the code. The host finds both under *People*.
- **A TV app such as VLC** can open a single film through a stream link.

## Watch alone

An invite link lets someone browse the whole library. A stream link opens one film in mpv, VLC or a TV app for 12 hours, with no sign-in. *Open to everyone* removes the need for a code.

## From the command line

On the server. If you are signed in as root, leave out `sudo`:

```
sudo fort add 'magnet:?xt=…' --wait     add a film and watch its progress
sudo fort choose 3f2a                    pick from a torrent with several videos
sudo fort list                           films, downloads and their short codes
sudo fort room bunny                     open a room and print its link
sudo fort link bunny                     stream link:  mpv "$(ssh root@server fort link bunny)"
sudo fort invite                         library invite
sudo fort status                         is everything running?
sudo fort passphrase                     new passphrase, signs the host out everywhere
sudo fort domain cinema.example.org      move the site to your own domain name
```

`sudo fort --help` shows the rest.

## Downloading through a VPN

Choose it during setup, or later:

```
sudo fort vpn setup mullvad              asks for your account number
sudo fort vpn setup ivpn --country ch    asks for your account ID
sudo fort vpn setup ~/tunnel.conf        any provider's WireGuard file
sudo fort vpn status                     is it up, and which address do other people see?
sudo fort vpn off
```

- **Neither provider has API keys.** The account number does that job, and it is the only credential on the account. Blanketfort uses it once to register this server, then forgets it.
- **Only downloads use the VPN.** The website is still served from the server's own address.
- **If the tunnel stops, downloads stop.** The torrent client lives in a network where the tunnel is the only way out.
- **Expect fewer peers.** Mullvad and IVPN both ended port forwarding in 2023, so other people cannot connect to you first. Torrents with few seeders may be slow or stall.
- Each install takes one of your account's device slots. `--destroy` gives an IVPN slot back by itself. For Mullvad it asks for your account number again, or tells you which device to remove.

## What plays, and how soon

Everything ends up as an H.264 MP4, which nearly every browser, phone and TV can play.

| A two-hour film in… | What happens | Time on two ordinary cores |
|---|---|---|
| H.264 | Repackaged. The picture is not touched | seconds to a few minutes |
| 1080p HEVC, 10-bit | Converted | a little over an hour |
| 4K HDR | Made smaller, turned into ordinary colours, converted | two to three hours |

These are worked out from short test clips, so a real film can take more or less. AV1, VP9 and older formats are converted too.

- **If you can choose, pick H.264.** It is ready almost at once, and it never waits behind a film that is being converted.
- **Otherwise, take more cores.** Converting uses every core there is, and a second one made it 1.8 times as fast. If you rent by the hour, take a bigger server for the evening.
- One audio track is kept, in stereo. Set `AUDIO_LANG` to choose the language.
- Archives, disc images and DVD folders are refused. So are films that only have Dolby Vision colours, and formats made for cameras and archives, such as ProRes. The page says why.

Each viewer needs the film's full bitrate, often 4 to 10 Mbit/s. Ten people watching together can use 100 Mbit/s of the server's upload.

## Settings

Edit `/etc/blanketfort/blanketfort.conf`, then run `sudo systemctl restart blanketfort-worker`.

| Setting | Default | Meaning |
|---|---|---|
| `MAX_HEIGHT` | `1080` | Converted films are made to fit a 16:9 screen of this height |
| `MAX_COPY_MBPS` | `20` | H.264 films above this bitrate are converted, so viewers can keep up |
| `ALWAYS_REENCODE` | `0` | `1` redraws every picture, so no original video data reaches a viewer. Slow |
| `AUDIO_LANG` | | Preferred audio track, for example `eng` |
| `ACTIVE_DOWNLOADS` | `3` | Downloads at the same time |

## Looking after it

Security updates install themselves every day, and the programs they touch are restarted. To upgrade Blanketfort, run the new `deploy.sh`: films, rooms and settings stay. `sudo fort logs` follows the logs, which name films only by random id.

## Tests

```
python3 -m unittest discover tests     needs ffmpeg and python3-psycopg for some of them
node --test tests/sync.test.mjs
tests/server/run.sh debian13           an empty server in a virtual machine, from setup to a film
```

[DESIGN.md](DESIGN.md) explains how it is built, why, what it defends against, and what has and has not been tested.

## Licence

**Free, unless you make money with it.** Film nights, hobby projects, schools and charities can use it, change it and pass it on. The exact terms are the [PolyForm Noncommercial License 1.0.0](LICENSE.md).

To earn money with it, for example by selling it, hosting it for paying customers or building it into a paid product, you need a paid licence first. Open an issue to ask for one.

By sending in a change, you agree that it may be offered under both licences.

The fonts, League Gothic and Atkinson Hyperlegible Next, are under the SIL Open Font License. The film in the pictures is *Big Buck Bunny*, © 2008 Blender Foundation, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
