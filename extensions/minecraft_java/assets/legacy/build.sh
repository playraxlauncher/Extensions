#!/bin/sh
# Builds playrax-legacy-launch.jar. Needs a JDK 8 (it runs in the oldest Java the game does) and LWJGL 2's jar:
#   ./build.sh path/to/lwjgl-2.9.4-nightly-20150209.jar [path/to/launchwrapper-1.12.jar …]
set -e
cd "$(dirname "$0")"
JAVAC=${JAVAC:-/usr/lib/jvm/java-8-openjdk/bin/javac}
out=$(mktemp -d)
cp="$1"; shift; for more in "$@"; do cp="$cp:$more"; done
"$JAVAC" -encoding UTF-8 -Xlint:-options -source 8 -target 8 -cp "$cp" -d "$out" src/org/playrax/legacy/*.java
rm -f playrax-legacy-launch.jar
(cd "$out" && printf 'Premain-Class: org.playrax.legacy.Agent\n' > manifest.txt && jar cfm legacy.jar manifest.txt org)
mv "$out/legacy.jar" playrax-legacy-launch.jar
rm -rf "$out"
