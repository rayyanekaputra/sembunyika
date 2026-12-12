# 3. run curl through the selected proxy and watch the live log (~15s)
Output demo/3-launch.gif
Source demo/common.tape

Hide
Type "SEMBUNYIKA_HIDE_IP=1 uv run sembunyika" Enter
Sleep 10s
Show

Sleep 1s
Enter Sleep 1.2s
# the app list wraps: up from the first browser lands on "other command"
Up Sleep 800ms
Type "curl -s https://api.ipify.org" Sleep 600ms
# after a launch sembunyika jumps to the apps tab by itself
Enter Sleep 2s
Enter Sleep 5s
Escape Sleep 1s

Hide
Type "q"
