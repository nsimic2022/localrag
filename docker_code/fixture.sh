#!/bin/bash
# Sample files every example starts with (in /work): folders, text, a log, a CSV, a hidden file, a script, an archive.
mkdir -p /work && cd /work || exit 1
mkdir -p docs/sub logs archive projects/demo
printf 'first line\nsecond line\nhello world\nERROR something failed\nlast line\n' > notes.txt
printf 'alpha\nbeta\ngamma\n' > file1.txt
printf 'alpha\nBETA\ndelta\n' > file2.txt
printf 'Report\n======\nAll good.\n' > docs/report.txt
printf '# Notes\n- one\n- two\n' > docs/notes.md
printf 'secret\n' > docs/.hidden
printf 'nested\n' > docs/sub/inner.txt
printf '2026-01-01 10:00:01 INFO start\n2026-01-01 10:00:02 ERROR disk full\n2026-01-01 10:00:03 WARN retry\n2026-01-01 10:00:04 ERROR timeout\n2026-01-01 10:00:05 INFO done\n' > logs/app.log
printf 'name,age,city\nana,31,Beograd\nmarko,25,Novi Sad\nivana,42,Nis\n' > data.csv
printf '#!/bin/bash\necho "Hello from script.sh"\n' > script.sh && chmod +x script.sh
printf 'print("hello from python")\n' > projects/demo/app.py
tar -czf backup.tar.gz docs 2>/dev/null
touch -d '2026-01-01 12:00' notes.txt file1.txt file2.txt data.csv 2>/dev/null
id demo >/dev/null 2>&1 || useradd -m demo 2>/dev/null
true
# a git repository in /work: commits, branches main/feature/hotfix, tag v1.0, remote origin (/srv/remote.git)
if command -v git >/dev/null 2>&1; then
  git config --global user.name "Demo User"; git config --global user.email demo@example.com
  git config --global init.defaultBranch main; git config --global advice.detachedHead false
  git init -q --bare /srv/remote.git
  cd /work && git init -q && git add -A && git commit -qm "first commit" && git tag v1.0
  echo "more" >> notes.txt && git commit -qam "second commit"
  echo "third" >> notes.txt && git commit -qam "third commit"
  git switch -qc feature && echo "feature work" > feature.txt && git add feature.txt && git commit -qm "feature work"
  git switch -q main && git branch hotfix
  git remote add origin /srv/remote.git && git push -q -u origin main feature 2>/dev/null
fi
true
