#!/bin/bash
# Assembles a highlight video: title card, then one scene per entry in script.json
# with its lower third and its line of narration, then the closing card.
#
#   assemble.sh <project-dir>
#
# The project directory holds script.json, scenes/*.webm, inserts/ (from
# render-inserts.mjs) and vo/*.wav (from narrate.py). Output goes to its out/.
set -euo pipefail
PROJECT="$(cd "${1:?usage: assemble.sh <project-dir>}" && pwd)"
cd "$PROJECT"

NAME="$(python3 -c "import json;print(json.load(open('script.json'))['slug'])")"
SCENES="$PROJECT/scenes"
WORK=work; OUTDIR=out
rm -rf "$WORK" "$OUTDIR"; mkdir -p "$WORK" "$OUTDIR"

TITLE_LEN=3.0
# The closing card lasts its line plus a beat, so a longer read never clips.
OUTRO_VO=$(ffprobe -v error -show_entries format=duration -of csv=p=0 vo/outro.wav)
OUTRO_LEN=$(echo "$OUTRO_VO + 1.0" | bc -l)
# Word-splits on purpose: it is a list of ffmpeg flags, not one argument.
V="-c:v libx264 -preset slow -crf 18 -pix_fmt yuv420p -r 30"

# --- title card: fades up from black ---
ffmpeg -y -v error -loop 1 -t "$TITLE_LEN" -i inserts/title.png \
  -vf "scale=1280:800,fade=t=in:st=0:d=0.6" $V "$WORK/v_title.mp4"
ffmpeg -y -v error -f lavfi -t "$TITLE_LEN" -i anullsrc=r=48000:cl=stereo \
  -c:a pcm_s16le "$WORK/a_title.wav"

# --- scenes ---
# Seconds to drop off the front of a scene that opens on a spinner or an empty
# state. Set per scene in script.json as "head"; the tail is made up by cloning
# the last frame, so a line is never rushed.
head_of() { python3 -c "
import json,sys
d=json.load(open('script.json'))
print(next((x.get('head',0) for x in d['scenes'] if x['id']==sys.argv[1]), 0))
" "$1"; }

# Narration starts a third of a second in, then silence out to the cut.
make_scene_audio() {
  ffmpeg -y -v error -i "vo/$1.wav" \
    -af "adelay=330|330,apad,afade=t=out:st=$(echo "$2 - 0.25" | bc):d=0.25" \
    -t "$2" -ar 48000 -ac 2 -c:a pcm_s16le "$WORK/a_$1.wav"
}

# Scenes whose picture is a talking-points slide rather than screen footage.
is_slide() { python3 -c "
import json,sys
d=json.load(open('script.json'))
sys.exit(0 if any(x['id']==sys.argv[1] and 'slide' in x for x in d['scenes']) else 1)
" "$1"; }

# Builds the slide: an opaque base, then one transparent layer faded in per point.
build_slide() {
  local s=$1 len=$2
  local n inputs filters chain i
  n=$(python3 -c "
import json
d=json.load(open('script.json'))
print(len(next(x for x in d['scenes'] if x['id']=='$s')['slide']['reveal']))")
  inputs=(-loop 1 -t "$len" -i "inserts/${s}_base.png")
  filters=""
  chain="[0:v]"
  for ((i = 0; i < n; i++)); do
    local at
    at=$(python3 -c "
import json
d=json.load(open('script.json'))
print(next(x for x in d['scenes'] if x['id']=='$s')['slide']['reveal'][$i])")
    inputs+=(-loop 1 -i "inserts/${s}_r${i}.png")
    filters+="[$((i + 1)):v]format=rgba,fade=t=in:st=${at}:d=0.45:alpha=1[l${i}];"
    chain+="[l${i}]overlay"
    [ $((i + 1)) -lt "$n" ] && chain+="[c${i}];[c${i}]"
  done
  ffmpeg -y -v error "${inputs[@]}" \
    -filter_complex "${filters}${chain},scale=1280:800[v]" \
    -map "[v]" -t "$len" $V "$WORK/v_$s.mp4"
}

SCENE_IDS=$(python3 -c "
import json
print(' '.join(x['id'] for x in json.load(open('script.json'))['scenes']))")
for s in $SCENE_IDS; do
  vo=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "vo/$s.wav")

  if is_slide "$s"; then
    len=$(echo "$vo + 1.4" | bc -l)
    build_slide "$s" "$len"
    make_scene_audio "$s" "$len"
    continue
  fi

  raw=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$SCENES/$s.webm")
  head=$(head_of "$s")
  # Long enough for the line plus the lead-in and a breath at the end.
  len=$(echo "a=$raw-$head; b=$vo+1.4; if (a>b) a else b" | bc -l)
  ffmpeg -y -v error -i "$SCENES/$s.webm" -loop 1 -i "inserts/$s.png" \
    -filter_complex "[0:v]trim=start=$head,setpts=PTS-STARTPTS,\
tpad=stop_mode=clone:stop_duration=8,scale=1280:800[bg];\
[1:v]format=rgba,fade=t=in:st=0.4:d=0.5:alpha=1,\
fade=t=out:st=4.8:d=0.5:alpha=1[ins];[bg][ins]overlay=0:0[v]" \
    -map "[v]" -t "$len" $V "$WORK/v_$s.mp4"
  make_scene_audio "$s" "$len"
done

# --- closing card: fades to black ---
ffmpeg -y -v error -loop 1 -t "$OUTRO_LEN" -i inserts/outro.png \
  -vf "scale=1280:800,fade=t=out:st=$(echo "$OUTRO_LEN - 0.6" | bc -l):d=0.6" $V "$WORK/v_outro.mp4"
ffmpeg -y -v error -i vo/outro.wav \
  -af "adelay=250|250,apad,afade=t=out:st=$(echo "$OUTRO_LEN - 0.25" | bc -l):d=0.25" \
  -t "$OUTRO_LEN" -ar 48000 -ac 2 -c:a pcm_s16le "$WORK/a_outro.wav"

# --- join ---
for k in v a; do
  : > "$WORK/list_$k.txt"
  for p in title $SCENE_IDS outro; do
    ext=mp4; [ "$k" = a ] && ext=wav
    echo "file '${k}_${p}.${ext}'" >> "$WORK/list_$k.txt"
  done
done
ffmpeg -y -v error -f concat -safe 0 -i "$WORK/list_v.txt" -c copy "$WORK/video.mp4"
ffmpeg -y -v error -f concat -safe 0 -i "$WORK/list_a.txt" -c copy "$WORK/audio.wav"

ffmpeg -y -v error -i "$WORK/video.mp4" -i "$WORK/audio.wav" \
  -c:v copy -c:a aac -b:a 192k -shortest -movflags +faststart \
  "$OUTDIR/$NAME.mp4"

ffprobe -v error -show_entries format=duration,size -of default=nw=1 \
  "$OUTDIR/$NAME.mp4"
