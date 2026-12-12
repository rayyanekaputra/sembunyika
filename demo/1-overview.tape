# 1. overview: move around the app (~14s)
Output demo/1-overview.gif
Source demo/common.tape

# start off-camera, give the feed time to fetch and test proxies
Hide
Type "SEMBUNYIKA_HIDE_IP=1 uv run sembunyika" Enter
Sleep 10s
Show

Sleep 1.5s
Down@400ms 4
Sleep 1s
Up@400ms 2
Sleep 1s
Type "p" Sleep 900ms
Type "p" Sleep 900ms
Type "p" Sleep 900ms
Type "p" Sleep 700ms
Type "/" Sleep 300ms
Type "sg" Sleep 1s
Enter Sleep 1s
Escape
Tab Sleep 1.5s
Tab Sleep 1s

Hide
Type "q"
