#!/bin/sh
# Regenerates the tiny test clips. The HEVC one mimics an iPhone slo-mo
# recording: 10-bit HEVC, `hvc1` tag, MOV, 240 fps on QuickTime's 600-tick
# timescale (which can't store 1/240 s exactly), moov atom first.
set -eu
cd "$(dirname "$0")"
ffmpeg -y -loglevel error -f lavfi -i testsrc=size=160x90:rate=240 -frames:v 480 \
  -c:v libx265 -x265-params log-level=error -pix_fmt yuv420p10le -tag:v hvc1 \
  -video_track_timescale 600 -movflags +faststart hevc_240fps.mov
ffmpeg -y -loglevel error -f lavfi -i testsrc=size=160x90:rate=30 -frames:v 15 \
  -c:v libx264 -pix_fmt yuv420p h264_30fps.mp4
ffmpeg -y -loglevel error -f lavfi -i testsrc=size=160x90:rate=30000/1001 -frames:v 15 \
  -c:v libx264 -pix_fmt yuv420p h264_29.97fps.mp4
