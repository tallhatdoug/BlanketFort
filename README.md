# Blanketfort

A cinema on a server you can throw away. Paste a torrent link and it downloads the film, checks it, makes it playable and puts it on a page. Watch it alone in any browser, or send friends one link and watch together, with a chat beside the film and a vote on what comes next.

Your own computer never touches the downloaded files. The server that does can be erased with one command.

## Set it up

**1. Rent a server.** Any VPS will do. Pick **Debian 13** or **Ubuntu 26.04**, at least 2 GB of memory, and disk space for twice your largest film. It should be a full virtual server (KVM), not a container, with ports 80 and 443 open.

**2. Run `deploy.sh` on it.** Press Enter three times.

```
scp blanketfort.tar.gz root@203.0.113.7:
ssh root@203.0.113.7
tar xzf blanketfort.tar.gz && cd blanketfort && ./deploy.sh
```

**3. Open the address it prints** and type the passphrase next to it. Paste a magnet link, and watch over HTTPS when it is ready.

You do not need a domain name. If you have one, point it at the server first and type it at the first question.

To erase everything: `./deploy.sh --destroy`, then delete the server at your provider so it stops costing money.

You can also do step 2 from your own computer, without signing in to the server: `./deploy.sh root@203.0.113.7`, and the same with `--destroy`. `--yes` skips the questions, and `./deploy.sh --help` lists every option.

### Ephemeral or persistent

|  | Ephemeral (default) | Persistent |
|---|---|---|
| After a restart | Everything is gone, for good | Everything comes back |
| Storage | Encrypted disk. The key exists only in memory | Ordinary files |
| After `--destroy` | Unreadable, because the key no longer exists | Deleted, but not overwritten |

## Add films

Sign in with the passphrase, paste a magnet link or a `.torrent` address, or drop a `.torrent` file on the page. The title goes up at once. Its letters fill in as the film downloads, then the line under it fills in while the film is made playable.

- **Names are cleaned up.** `www.Site.com - The.Long.Day.1998.1080p.BluRay.x264-GRP` becomes *The Long Day (1998)*. Rename anything that comes out wrong.
- **Only the film and its subtitles are kept.** Text files, pictures, programs, samples, trailers, extras and adverts are skipped, and any scraps of them are deleted unopened. If a torrent has several copies of the same video, the largest wins.
- **Subtitles are vetted.** Text subtitles are kept, whether they are inside the file or next to it. Each is reduced to plain words and timings, adverts are taken out, and the menu shows the language instead of a file name. Picture-based subtitles (from Blu-ray and DVD) are not supported.

## Watch together

Choose *Open a room*, or *Watch together* under a film, and send people the link. There is one link for everyone. They type a name and they are in.

|  | Host | Moderator | Viewer |
|---|---|---|---|
| Watch in sync, chat, vote, own volume and subtitles | yes | yes | yes |
| Play, pause, skip, choose the film, start a vote | yes | yes | no |
| Remove viewers and their messages | yes | yes | no |
| Choose moderators, change the link, close the room | yes | no | no |

- **Moderators.** Open *People*, or click a name in the chat, and choose *Make moderator*.
- **Voting.** *Let everyone vote* puts the library to a vote, for the first film or the next one. Viewers can see your film titles while a vote is open, but they can only watch what the room is showing.
- **Chat.** It lasts as long as the room, and is deleted with it. Links in messages are plain text and cannot be clicked.
- **Removing someone** also stops their connection from coming back through the same link. If they return from another one, choose *Change the link*. Everyone already inside can stay.
- **Keys.** Space pauses, arrows skip, `F` is full screen, `M` mutes, `C` hides the chat.

## Watch alone

An invite link lets someone browse the whole library. A stream link opens one film in mpv, VLC or a TV app for 12 hours, with no sign-in. *Open to everyone* removes the need for a code.

## From the command line

On the server:

```
sudo fort add 'magnet:?xt=…' --wait     add a film and watch its progress
sudo fort list                           films, downloads and their short codes
sudo fort room bunny                     open a room and print its link
sudo fort link bunny                     stream link:  mpv "$(ssh root@server fort link bunny)"
sudo fort invite                         library invite
sudo fort status                         is everything running?
sudo fort passphrase                     new passphrase, signs the host out everywhere
```

`sudo fort --help` shows the rest.

## Downloading through a VPN

Choose it during setup, or later:

```
sudo fort vpn setup mullvad              asks for your account number
sudo fort vpn setup ivpn --country ch    asks for your account ID
sudo fort vpn setup ~/tunnel.conf        any provider's WireGuard file
sudo fort vpn status
```

- **Neither provider has API keys.** The account number does that job, and it is the only credential on the account. Blanketfort uses it once to register this server, then forgets it.
- **Only downloads use the VPN.** The website is still served from the server's own address.
- **If the tunnel stops, downloads stop.** The torrent client lives in a network where the tunnel is the only way out.
- **Expect fewer peers.** Mullvad and IVPN both ended port forwarding in 2023, so other people cannot connect to you first. Torrents with few seeders may be slow or stall.
- Each install takes one of your account's device slots. `--destroy` gives an IVPN slot back by itself. For Mullvad it asks for your account number again, or tells you which device to remove.

## What plays, and how soon

Everything ends up as an H.264 MP4, which nearly every browser, phone and TV can play.

- **H.264 films** are repackaged without touching the picture. This takes seconds to a few minutes.
- **HEVC, AV1, VP9, 10-bit, HDR and older formats** are converted. On two ordinary cores, 1080p HEVC ran at about 1.6 times normal speed, so a two-hour film takes well over an hour. If you can choose, pick H.264.
- One audio track is kept, in stereo. Set `AUDIO_LANG` to choose the language.
- Archives, disc images and DVD folders are refused.

Each viewer needs the film's full bitrate, often 4 to 10 Mbit/s. Ten people watching together can use 100 Mbit/s of the server's upload.

## Settings

Edit `/etc/blanketfort/blanketfort.conf`, then run `sudo systemctl restart blanketfort-worker`.

| Setting | Default | Meaning |
|---|---|---|
| `MAX_HEIGHT` | `1080` | Converted films are scaled down to this height |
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
```

[DESIGN.md](DESIGN.md) explains how it is built, why, what it defends against, and what has and has not been tested.

The fonts, League Gothic and Atkinson Hyperlegible Next, are under the SIL Open Font License. The code has no licence yet: add one before you publish it.
