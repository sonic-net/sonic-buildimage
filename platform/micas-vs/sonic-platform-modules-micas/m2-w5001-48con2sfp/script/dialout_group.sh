#!/bin/bash

groupadd -f dialout

awk -F: '$3 >= 1000 && $1 != "nobody" {print $1}' /etc/passwd |
while read -r user; do
    usermod -aG dialout "$user"
done
