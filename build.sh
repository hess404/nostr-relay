#!/bin/sh
set -eu
cd "$(dirname "$0")"
rev=e46ed5f0d7c883f96614235a693ca9a3422c7234
src=".build/strfry-$rev"
mkdir -p bin "$src"
if [ ! -d "$src/.git" ]; then
    git init -q "$src"
fi
if ! git -C "$src" cat-file -e "$rev^{commit}" 2>/dev/null; then
    git -C "$src" fetch --depth=1 https://github.com/Mrwh0/strfry.git "$rev"
fi
git -C "$src" switch --detach "$rev"
git -C "$src" submodule update --init
make -C "$src" setup-golpe
make -C "$src" -j"${JOBS:-2}"
install -m 755 "$src/strfry" bin/strfry.new
mv bin/strfry.new bin/strfry
