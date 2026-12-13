#!/bin/sh
# Regenerates the tiny test clips. The HEVC ones mimic an iPhone 15 Pro slo-mo
# original: Main 4:2:0 HEVC `hvc1` MOV on a 240 fps clock with 1/2400 s
# timestamps, frames missing from that clock, and the odd frame a tick off.
set -eu
cd "$(dirname "$0")"
hevc_240() { # $1: select expression for the frames kept, $2: output name
  ffmpeg -y -loglevel error -f lavfi -i testsrc=size=160x90:rate=240:duration=2 \
    -vf "select='$1',settb=1/2400,setpts='PTS+if(eq(mod(N\,7)\,5)\,1\,0)'" \
    -fps_mode passthrough -enc_time_base 1/2400 \
    -c:v libx265 -x265-params log-level=error -pix_fmt yuv420p -tag:v hvc1 \
    -video_track_timescale 2400 -movflags +faststart "$2"
}
# 2 of every 8 frames missing: 1 gap in 6 skips ticks (a real indoor clip: about 1 in 5).
hevc_240 "not(between(mod(n\,8)\,1\,2))" hevc_240fps_dropped.mov
# Most gaps skip ticks, so the typical gap is not one tick.
hevc_240 "not(mod(mod(n\,7)\,3))" hevc_240fps_mostly_dropped.mov
ffmpeg -y -loglevel error -f lavfi -i testsrc=size=160x90:rate=30 -frames:v 15 \
  -c:v libx264 -pix_fmt yuv420p h264_30fps.mp4
ffmpeg -y -loglevel error -f lavfi -i testsrc=size=160x90:rate=30000/1001 -frames:v 15 \
  -c:v libx264 -pix_fmt yuv420p h264_29.97fps.mp4
# Frame 5 lands 0.4 ms after frame 4: closer than MediaPipe's whole-millisecond timestamps allow.
ffmpeg -y -loglevel error -f lavfi -i testsrc=size=160x90:rate=30:duration=0.5 \
  -vf "settb=1/24000,setpts='if(eq(N\,5)\,4*800+10\,N*800)'" \
  -fps_mode passthrough -enc_time_base 1/24000 -video_track_timescale 24000 \
  -c:v libx264 -pix_fmt yuv420p h264_close_frames.mp4
