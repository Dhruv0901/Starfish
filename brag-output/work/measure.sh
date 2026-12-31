# ink box of each line in the last scene, and how far its centre is from the frame's centre
FF=$(ls -d /c/Users/dhruv/AppData/Local/Microsoft/WinGet/Packages/Gyan*/*/bin/ffmpeg.exe)
m(){ "$FF" -hide_banner -loop 1 -t 0.1 -i $1 -vf "format=gbrp,extractplanes=b,crop=$2,bbox=min_val=130" -f null - 2>&1 | grep -oE 'x1:[0-9]+ x2:[0-9]+ y1:[0-9]+ y2:[0-9]+' | head -1 | tr ':' ' ' | awk -v n="$3" -v y0="$4" -v W=$5 -v H=$6 '{printf "%-18s x off %+.1f   y %d-%d  y off %+.1f\n",n,($2+$4+1)/2-W/2,$6+y0,$8+y0,($6+$8+1)/2+y0-H/2}'; }
m stills/25.png 1920:1080:0:0 h-all 0 1920 1080; m stills/25.png 1920:560:0:0 h-logo 0 1920 1080; m stills/25.png 1920:520:0:560 h-punch 560 1920 1080
m stills-v/25.png 1080:1920:0:0 v-all 0 1080 1920; m stills-v/25.png 1080:850:0:0 v-logo 0 1080 1920
m stills-v/25.png 1080:150:0:875 v-describe 875 1080 1920; m stills-v/25.png 1080:125:0:1025 v-find 1025 1080 1920; m stills-v/25.png 1080:130:0:1150 v-add 1150 1080 1920
