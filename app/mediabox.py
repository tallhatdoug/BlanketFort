#!/usr/bin/python3 -I
"""The sealed room for untrusted files.

systemd starts a fresh copy of this for every file, with no network, no database, no secrets,
a read-only view of the downloads and one writable folder. It inspects a downloaded file and
writes a new MP4, subtitles and a poster. Nothing from the original container is ever served.

It reads one JSON line on stdin and answers with JSON lines on stdout:
    {"source": "...", "subs": [{"path": "...", "page": "cp1251"}], "out": "<id>", "settings": {...}}
    {"progress": 0.42}  ...  {"done": {...}}  or  {"failed": "why"}
With "only_quick", a film whose picture has to be converted is answered with {"later": true}.

This file imports nothing from the rest of the app on purpose.
"""

import json
import os
import re
import shutil
import subprocess
import sys

INCOMING = os.environ.get("BLANKETFORT_INCOMING", "/srv/blanketfort/incoming")
WORK = os.environ.get("BLANKETFORT_WORK", "/srv/blanketfort/work")

# Only plain local files, only these containers, only these decoders. Playlist formats such as
# HLS and concat, which can make ffmpeg open other files or addresses, are left out.
FORMATS = ("matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,avi,mpegts,mpeg,mpegvideo,flv,asf,ogg,"
           "srt,ass,webvtt")
CODECS = ("h264,hevc,libdav1d,av1,vp8,vp9,libvpx,libvpx-vp9,mpeg4,msmpeg4v3,msmpeg4,mpeg2video,"
          "mpeg1video,vc1,wmv3,wmv2,theora,flv,h263,mjpeg,aac,aac_latm,ac3,eac3,dca,truehd,mlp,"
          "flac,mp3,mp3float,mp2,mp2float,opus,libopus,vorbis,alac,wmav2,wmapro,pcm_s16le,"
          "pcm_s24le,pcm_s16be,pcm_bluray,pcm_dvd,subrip,srt,ass,ssa,webvtt,mov_text")
GUARD = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS, "-codec_whitelist", CODECS]
TEXT_SUBTITLES = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text"}


class Problem(Exception):
    """Something about the file that the person should be told."""


def say(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def number(value, default=0.0):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result == result and abs(result) < 1e15 else default


def probe(path):
    done = subprocess.run(
        ["ffprobe", "-v", "error", *GUARD, "-show_format", "-show_streams", "-of", "json",
         f"file:{path}"], capture_output=True, timeout=300, check=False)
    try:
        info = json.loads(done.stdout or b"{}")
    except ValueError:
        info = {}
    if done.returncode or not info.get("streams"):
        reason = done.stderr.decode("utf-8", "replace").strip().splitlines()
        print("probe failed:", reason[-3:], file=sys.stderr)
        left_out = re.search(r"Codec \((\w+)\) not on whitelist", " ".join(reason))
        if left_out:
            raise Problem(f"This is stored as {left_out[1]}, a format that is not supported here.")
        raise Problem("This is not a video file we can read, whatever its name says.")
    if not number(info.setdefault("format", {}).get("duration")):
        info["format"]["duration"] = measure(path)
    return info


def measure(path):
    """The length of a file that does not say, such as a recording that was interrupted. This
    has to read all of it."""
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-nostats", "-progress", "pipe:1", *GUARD, "-i", f"file:{path}",
                           "-map", "0:v:0", "-c", "copy", "-f", "null", "-"], capture_output=True, timeout=3600, check=False)
    times = re.findall(rb"out_time_us=(\d+)", done.stdout)
    return int(times[-1]) / 1e6 if times else 0


def frame_rate(stream):
    top, _, bottom = str(stream.get("avg_frame_rate", "")).partition("/")
    rate = number(top) / (number(bottom) or 1)
    return rate if 1 <= rate <= 240 else 25.0


def make_plan(info, settings):
    """Decide what to keep and what to convert. Pure function of ffprobe's output."""
    streams = info["streams"]
    videos = [s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")]
    if not videos:
        raise Problem("There is no picture in this file.")
    video = videos[0]
    width, height = int(number(video.get("width"))), int(number(video.get("height")))
    duration = number(info.get("format", {}).get("duration")) or number(video.get("duration"))
    if duration < 1 or not 16 <= width <= 8192 or not 16 <= height <= 8192:
        raise Problem("This file has no usable length or picture size.")

    # Dolby Vision comes in kinds that ordinary players understand as well, and one that they do
    # not. Converted without Dolby's own mathematics, that one turns out green and purple.
    if any("dv_profile" in extra and not number(extra.get("dv_bl_signal_compatibility_id"))
           for extra in video.get("side_data_list", [])):
        raise Problem("This version only has Dolby Vision colours, which cannot be converted here. "
                      "Look for one that also says HDR10, HDR or SDR.")

    rate = number(info.get("format", {}).get("bit_rate")) / 1e6
    interlaced = video.get("field_order") in ("tt", "bb", "tb", "bt")
    keep_video = (
        not settings.get("always_reencode")
        and video.get("codec_name") == "h264"
        and video.get("profile") in ("Constrained Baseline", "Baseline", "Main", "High")
        and video.get("pix_fmt") in ("yuv420p", "yuvj420p")
        and number(video.get("level"), 99) <= 52
        and not interlaced
        and rate <= settings.get("max_copy_mbps", 20))

    audio = choose_audio([s for s in streams if s.get("codec_type") == "audio"],
                         settings.get("audio_lang", ""))
    keep_audio = bool(audio) and (
        audio.get("codec_name") == "aac" and audio.get("profile") in ("LC", None)
        and number(audio.get("channels")) <= 2)

    size = fit(settings.get("max_height", 1080))
    filters = []
    if not keep_video:
        if interlaced:
            filters.append("bwdif=mode=send_frame")
        curve = video.get("color_transfer")
        if curve in ("smpte2084", "arib-std-b67"):     # high dynamic range, to ordinary range
            # Files often name the curve and leave out the rest, which is always the same. The
            # picture is made smaller first, because everything after that is slow, and 4K has
            # four times the pixels.
            filters += [f"setparams=color_primaries=bt2020:color_trc={curve}:colorspace=bt2020nc:range=tv",
                        f"zscale={size}:t=linear:npl=100", "format=gbrpf32le", "zscale=p=bt709",
                        "tonemap=hable:desat=0", "zscale=t=bt709:m=bt709:r=tv"]
        else:
            filters.append(f"scale={size}")
        filters.append("format=yuv420p")
    subtitles = [s for s in streams if s.get("codec_type") == "subtitle"
                 and s.get("codec_name") in TEXT_SUBTITLES][:40]
    return {"duration": duration, "fps": frame_rate(video), "filters": filters,
            "video": video["index"], "keep_video": keep_video,
            "audio": audio["index"] if audio else None, "keep_audio": keep_audio,
            "subtitles": subtitles}


def fit(limit):
    """The size to scale to: inside a 16:9 frame of this height, never larger, in even numbers.

    Height alone is not enough. Most films are wider than 16:9, and would keep up to 1.8 times
    the pixels, with all the work and data that costs.
    """
    by = f"min(1,min({limit * 16 / 9:.0f}/iw,{limit}/ih))"
    return f"w='trunc(iw*{by}/2+0.01)*2':h='trunc(ih*{by}/2+0.01)*2'"


def choose_audio(tracks, language):
    """Preferred language first, then the file's own default, never a commentary track."""
    def rank(track):
        tags = {k.lower(): str(v).lower() for k, v in track.get("tags", {}).items()}
        commentary = "comment" in tags.get("title", "") or track.get("disposition", {}).get("comment")
        return (bool(commentary), not (language and tags.get("language") == language.lower()),
                not track.get("disposition", {}).get("default"), track["index"])
    return min(tracks, key=rank, default=None)


def convert_command(source, target, plan):
    command = ["ffmpeg", "-nostdin", "-v", "error", "-nostats", "-progress", "pipe:1", "-y",
               *GUARD, "-fflags", "+genpts", "-i", f"file:{source}", "-map", f"0:{plan['video']}"]
    if plan["audio"] is not None:
        command += ["-map", f"0:{plan['audio']}"]
    command += ["-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn"]
    if plan["keep_video"]:
        command += ["-c:v", "copy"]
    else:
        command += ["-vf", ",".join(plan["filters"]), "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "21", "-maxrate", "8M", "-bufsize", "16M", "-profile:v", "high",
                    "-g", str(round(plan["fps"] * 2))]
    if plan["keep_audio"]:
        command += ["-c:a", "copy"]
    else:
        command += ["-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
                    "-af", "aresample=async=1:first_pts=0"]
    return command + ["-tag:v", "avc1", "-max_muxing_queue_size", "4096",
                      "-movflags", "+faststart", "-f", "mp4", f"file:{target}"]


def convert(source, target, plan):
    errors = open(os.path.join(os.path.dirname(target), "ffmpeg.log"), "w+b")
    with errors, subprocess.Popen(convert_command(source, target, plan), stdout=subprocess.PIPE,
                                  stderr=errors, stdin=subprocess.DEVNULL) as running:
        try:
            for line in running.stdout:
                name, _, value = line.decode("ascii", "replace").strip().partition("=")
                if name == "out_time_us":
                    say({"progress": round(min(1, number(value) / 1e6 / plan["duration"]), 4)})
        except BrokenPipeError:       # the worker hung up: the film was removed
            running.kill()
            raise
        code = running.wait()
        if code:
            errors.seek(0)
            print("ffmpeg failed:", errors.read()[-1500:].decode("utf-8", "replace"), file=sys.stderr)
            raise Problem("The video could not be converted. The file may be damaged.")
    os.unlink(errors.name)


def check_result(target, plan):
    """Look at what we made before anyone else does."""
    info = probe(target)
    kinds = [(s.get("codec_type"), s.get("codec_name")) for s in info["streams"]]
    length = number(info["format"].get("duration"))
    if kinds not in ([("video", "h264")], [("video", "h264"), ("audio", "aac")]):
        raise Problem("The converted file did not come out as H.264 video.")
    if abs(length - plan["duration"]) > max(3, plan["duration"] * 0.02):
        raise Problem("The converted file is shorter than the original, so the original is "
                      "probably damaged.")
    shown = min(length, number(info["streams"][0].get("duration")) or length)
    if length - shown > max(30, length * 0.05):        # a little more sound than picture is normal
        raise Problem("The picture stops long before the sound does, so the original is probably damaged.")
    for moment, picture in ((0.12, "poster.jpg"), (0.92, "tail.jpg")):
        path = os.path.join(os.path.dirname(target), picture)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *GUARD,
                        "-ss", f"{shown * moment:.2f}", "-i", f"file:{target}", "-frames:v", "1",
                        "-vf", "scale=640:-2", "-q:v", "4", "-update", "1", f"file:{path}"],
                       timeout=300, check=False, stderr=subprocess.DEVNULL)
        if not os.path.exists(path):
            raise Problem("The converted video does not play all the way through.")
    os.unlink(path)
    video = info["streams"][0]
    return {"duration": length, "width": int(number(video.get("width"))),
            "height": int(number(video.get("height"))), "size": os.path.getsize(target)}


def quiet_moments(target, length):
    """Good places for an intermission: the longest silence around the middle and around every
    full hour, so that it does not come in the middle of a sentence."""
    found = []
    for mark in (length / 2, *range(3600, int(length), 3600)):
        reach = min(180, length / 10)
        done = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", *GUARD, "-ss", f"{mark - reach:.2f}",
                               "-t", f"{2 * reach:.2f}", "-i", f"file:{target}", "-map", "0:a:0", "-af",
                               "silencedetect=noise=-38dB:d=0.5", "-f", "null", "-"],
                              capture_output=True, timeout=300, check=False)
        silences = [(number(lasted), number(end)) for end, lasted in re.findall(
            rb"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", done.stderr)]
        if silences:
            lasted, end = max(silences)
            found.append(round(mark - reach + end - lasted / 2, 2))
    return found


def embedded_subtitles(source, folder, plan):
    """Text subtitle tracks inside the file, as WebVTT. A broken track is skipped."""
    found = []
    if not plan["subtitles"]:
        return found
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", *GUARD, "-i", f"file:{source}"]
    for n, track in enumerate(plan["subtitles"]):
        command += ["-map", f"0:{track['index']}", "-c:s", "webvtt", "-f", "webvtt",
                    f"file:{folder}/sub-{n}.vtt"]
    subprocess.run(command, timeout=3600, check=False, stderr=subprocess.DEVNULL)
    for n, track in enumerate(plan["subtitles"]):
        tags = {k.lower(): str(v) for k, v in track.get("tags", {}).items()}
        found.append({"n": n, "lang": tags.get("language", "")[:12], "label": tags.get("title", "")[:120]})
    return found


def separate_subtitles(files, folder, start):
    """Subtitle files next to the film. Old ones use the code page of their language."""
    found = []
    for n, (path, page) in enumerate(files, start):
        with open(path, "rb") as handle:
            data = handle.read(8 << 20)
        encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            text = data.decode(page, "replace")
        extension = os.path.splitext(path)[1].lower()
        clean = os.path.join(folder, f"clean{extension}")
        with open(clean, "w", encoding="utf-8") as handle:
            handle.write(text)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *GUARD, "-i", f"file:{clean}",
                        "-c:s", "webvtt", "-f", "webvtt", f"file:{folder}/sub-{n}.vtt"],
                       timeout=120, check=False, stderr=subprocess.DEVNULL)
        os.unlink(clean)
        found.append({"n": n, "lang": "", "label": os.path.splitext(os.path.basename(path))[0][-120:]})
    return found


def inside(root, relative):
    """Resolve a path and refuse anything that leaves its folder, links included."""
    path = os.path.realpath(os.path.join(root, relative))
    if not path.startswith(os.path.realpath(root) + os.sep) or not os.path.isfile(path):
        raise Problem("A downloaded file is missing.")
    return path


def work(job):
    if not re.fullmatch(r"[0-9a-f-]{36}", job["out"]):
        raise Problem("Bad job.")
    source = inside(INCOMING, job["source"])
    plan = make_plan(probe(source), job["settings"])
    if job.get("only_quick") and not plan["keep_video"]:
        return None
    folder = os.path.join(WORK, job["out"])
    shutil.rmtree(folder, ignore_errors=True)
    os.mkdir(folder)
    target = os.path.join(folder, "video.mp4")
    convert(source, target, plan)
    say({"progress": 1})
    result = check_result(target, plan)
    subtitles = embedded_subtitles(source, folder, plan)
    outside = [(inside(INCOMING, sub["path"]), sub["page"]) for sub in job["subs"]]
    subtitles += separate_subtitles(outside, folder, len(subtitles))
    # A track that produced no cues is dropped along with its file.
    kept = []
    for track in subtitles:
        path = os.path.join(folder, f"sub-{track['n']}.vtt")
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as handle:
                if any("-->" in line for line in handle):
                    kept.append(track)
                    continue
            os.unlink(path)
    result.update(subs=kept, quiet=quiet_moments(target, result["duration"]),
                  method="copied" if plan["keep_video"] else "converted")
    return result


def main():
    os.umask(0o002)
    line = sys.stdin.readline(1 << 20)
    if not line:                      # the worker hung up before asking for anything
        return
    try:
        done = work(json.loads(line))
        say({"done": done} if done else {"later": True})
    except Problem as problem:
        say({"failed": str(problem)})
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    except subprocess.TimeoutExpired:
        say({"failed": "Reading this file took too long."})


if __name__ == "__main__":
    main()
