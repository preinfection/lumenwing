#!/bin/bash
# Runs build-darling.sh (stripping Windows line endings) and logs to /root/darling-build.log
sed 's/\r$//' /mnt/c/Users/ekfb2/projects/macrun/wsl/build-darling.sh > /root/build-darling.sh
bash /root/build-darling.sh > /root/darling-build.log 2>&1
echo "EXIT=$?" >> /root/darling-build.log
