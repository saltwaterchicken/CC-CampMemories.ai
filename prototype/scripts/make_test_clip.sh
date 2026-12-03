#!/usr/bin/env bash
# Synthetic 42-second test clip: alternating "calm" shots (flat, quiet) and "action" shots
# (moving pattern, loud noise). Calm shots are mid-grey tones, so none counts as night footage. Tests the pipeline's mechanics only; it says nothing about edit quality.
set -euo pipefail
out="${1:-samples/synthetic.mp4}"
mkdir -p "$(dirname "$out")"
S=1920x1080; R=30
ffmpeg -y -v error \
  -f lavfi -i "color=c=gray:s=$S:r=$R:d=8" \
  -f lavfi -i "testsrc2=s=$S:r=$R:d=6" \
  -f lavfi -i "color=c=olive:s=$S:r=$R:d=8" \
  -f lavfi -i "mandelbrot=s=$S:r=$R,trim=duration=6" \
  -f lavfi -i "smptebars=s=$S:r=$R:d=8" \
  -f lavfi -i "testsrc=s=$S:r=$R:d=6" \
  -f lavfi -i "sine=f=220:d=8,volume=0.02" \
  -f lavfi -i "anoisesrc=d=6:a=0.5" \
  -f lavfi -i "sine=f=330:d=8,volume=0.02" \
  -f lavfi -i "anoisesrc=d=6:a=0.5:c=pink" \
  -f lavfi -i "sine=f=440:d=8,volume=0.02" \
  -f lavfi -i "anoisesrc=d=6:a=0.5" \
  -filter_complex "\
[0:v]format=yuv420p,setsar=1[v0];[1:v]format=yuv420p,setsar=1[v1];[2:v]format=yuv420p,setsar=1[v2];\
[3:v]format=yuv420p,setsar=1[v3];[4:v]format=yuv420p,setsar=1[v4];[5:v]format=yuv420p,setsar=1[v5];\
[6:a]aformat=sample_rates=48000:channel_layouts=stereo[a0];[7:a]aformat=sample_rates=48000:channel_layouts=stereo[a1];\
[8:a]aformat=sample_rates=48000:channel_layouts=stereo[a2];[9:a]aformat=sample_rates=48000:channel_layouts=stereo[a3];\
[10:a]aformat=sample_rates=48000:channel_layouts=stereo[a4];[11:a]aformat=sample_rates=48000:channel_layouts=stereo[a5];\
[v0][a0][v1][a1][v2][a2][v3][a3][v4][a4][v5][a5]concat=n=6:v=1:a=1[v][a]" \
  -map "[v]" -map "[a]" -c:v h264_videotoolbox -b:v 12M -c:a aac -b:a 192k "$out"
echo "$out"
