# bash finish.sh <h|v>: renders both halves, bakes in the poster and adds the music
FF=$(ls -d /c/Users/dhruv/AppData/Local/Microsoft/WinGet/Packages/Gyan*/*/bin/ffmpeg.exe)
if [ "$1" = v ]; then export VERTICAL=1; S=stills-v; O=../brag-vertical; else S=stills; O=../brag; fi
node render.mjs stills 9.6 17 >/dev/null
[ "$2" = tail ] || node render.mjs video "$FF" 0 378 $1a.mp4 & node render.mjs video "$FF" 378 780 $1b.mp4 & wait
"$FF" -y -loglevel error -i $S/9.6.png -q:v 2 $O.jpg
"$FF" -y -loglevel error -i $1a.mp4 -i $1b.mp4 -i $S/9.6.png -i music.wav -filter_complex "[0:v]trim=end_frame=378,setpts=PTS-STARTPTS[x];[x][1:v]concat=n=2:v=1[j];[2:v]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[p];[j][p]overlay=0:0:enable='eq(n,0)',format=yuv420p[v];[3:a]volume=2.7dB,alimiter=limit=0.84:level=false[a]" -map "[v]" -map "[a]" -c:v libx264 -crf 17 -preset medium -colorspace bt709 -color_primaries bt709 -color_trc bt709 -r 30 -c:a aac -b:a 192k -t 26 -movflags +faststart $O.mp4
"${FF%ffmpeg.exe}ffprobe.exe" -v error -count_frames -show_entries stream=codec_name,width,height,nb_read_frames,duration -of compact $O.mp4
