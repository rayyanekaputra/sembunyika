# 2. copy a proxy with y, then paste it in the shell (~12s)
Output demo/2-copy.gif
Source demo/common.tape

Hide
Type "SEMBUNYIKA_HIDE_IP=1 uv run sembunyika" Enter
Sleep 10s
Show

Sleep 1s
Down@400ms 2
Sleep 800ms
Type "y" Sleep 1.2s
Down@500ms 1
Sleep 600ms
Enter Sleep 2s
Type "q" Sleep 800ms
Type "echo $(wl-paste)" Sleep 400ms
Enter Sleep 2.5s
