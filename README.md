# tools

**the right tool for the job**

## get started

### macOS & linux

``````bash
git clone blemli/tools
cd tools
chmod +x install.sh && ./install.sh
``````

or if you are lazy:

```bash
curl -L blem.li/tools_mac | sh
```

### Windows

```powershell
git clone blemli/tools
cd tools
./install.ps1
```

or if you are lazy:

``````powershell
irm blem.li/tools_win | iex
``````



> [!IMPORTANT]
>
> Get Help with `<mytool> --help`



## tools

|                  |                                                           | usage                       | mac  | win  | linux |
| ---------------- | --------------------------------------------------------- | --------------------------- | ---- | ---- | ----- |
| **purgedl**    | remove files  older than 7 days from download folder | `purgedl`                   | ✅   |      |       |
| **yutub**        | dowload youtube video as .mp3                             | `yutub [URL]`               | ✅   |      |       |
| **svg2scalable** | make svg files scalable                                   | `svg2scalable [PATH]`       | ✅   |      |       |
| **ghloc**        | write the LOC of this project to its gh description       | `ghloc`                     | ✅   |      |       |
| **mac2vendor**   | return the vendor of a MAC address                        | `mac2vendor [MAC]`          | ✅   |      |       |
| **csv2json**     | convert CSV files to JSON       | `csv2json [INPUT] [OUTPUT]` | ✅   |      |       |
| **verse**        | retrieve bible verses, list the books in your language    | `verse [VERSE]` / `verse --books` | ✅   |      |       |
| **dirtygit**     | show git repositories with uncommited or unpushed changes | `dirtygit`                  | ✅   |      |       |
| **git-reorder**  | reorder the last commits: numbered log, interactive rebase of the last N, or positions/hashes in the new order without an editor | `git reorder` / `git reorder [N]` / `git reorder 1 3 2` | ✅   |      |       |
| **vcf2img** | extract the image from a contact | `vcf2img [INPUT] [OUTPUT]` | ✅ | | |
| **drivefind**    | detect a newly plugged-in drive and print its mount point (or device path with `--dev`) | `drivefind [--dev]`         | ✅   |      |       |

