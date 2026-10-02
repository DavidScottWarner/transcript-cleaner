# Transcript Cleaner

Transcript Cleaner is a desktop program for preparing qualitative interview transcripts. You open a transcript file. The program can produce a cleaned copy that is easier to read and analyze: it applies a dictionary of corrections you control, and it can tidy transcription artifacts according to a cleaning level you choose. For transcripts that did not come from Zoom, it can also repair who is speaking. A second step reads the transcript for details that could identify a participant or someone they mention, and shows those places for you to review. Nothing is written over your original file. You choose if and where to save a new file.

**Before you use this with real interviews:** the tool sends transcript text to Anthropic's Claude API, which is a service on the internet. Confirm that this is permitted by your ethics approval and by what participants agreed to in their consent.

## Get an API key, without putting it in the code

1. Create an account at [Anthropic's console](https://console.anthropic.com/).
2. Create an API key there. Copy it and keep it private.
3. Do not paste the key into any file in this folder, and do not type it into the program's code.
4. Start the program (see below). On the **Clean Transcript** screen, the first time you clean a file, a window asks you to type the key. The program stores it on your computer, outside this folder, in a private settings file (see [What the program saves](#what-the-program-saves-and-where)).
5. The **De-identify** screen uses that same saved key. Enter the key from **Clean Transcript** once before you use **De-identify**.

## Install

You need Python 3. On a Mac, open **Terminal** (in Applications → Utilities).

Go to this folder. If you are not sure of the path, you can drag the folder onto the Terminal window after you type `cd` and a space:

```bash
cd "/path/to/Transcript Cleaner v.4"
```

Create a private folder for the program's add-on packages, then install them:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If `python3` is not found, install Python from [python.org](https://www.python.org/downloads/) and try again.

## Start the program

With the private package folder still active (`source .venv/bin/activate` if you opened a new Terminal window), run:

```bash
python3 transcript_cleaner.py
```

On a Mac you can instead double-click `transcript_cleaner/launch_transcript_cleaner.command`. The first time, if macOS blocks it, right-click the file, choose **Open**, and confirm.

The `transcript_cleaner` folder is the program. `transcript_cleaner.py` and the launch script are two ways to open it. You only need one of those ways. You do need the `transcript_cleaner` folder.

The first time you start the program, it asks you to choose a folder for dictionaries. If that folder is missing, or if `Default.json` inside it is missing, the program creates the folder and an empty dictionary instead of stopping.

## What you can open and save

- **Open:** `.vtt` (including Zoom), `.txt`, `.docx`, or `.pdf`
- **Save a cleaned transcript or a de-identification report:** `.txt`, `.docx`, or `.pdf`, in whatever location you choose

## What the program saves, and where

These files stay on your computer. They are not part of the copy of the program you would put on GitHub.

| What | Where |
| --- | --- |
| Your API key, the dictionary folder you chose, and related settings | A file named `config.json` inside a hidden folder in your home directory: `~/.transcript_cleaner/` |
| A short history used to estimate how long a run may take | `~/.transcript_cleaner/timing_history.json` |
| Dictionaries of terms to correct (each dictionary is one `.json` file, starting with an empty `Default.json`) | The folder you chose. If you point it at `Dictionary Files` next to the program, that folder is created when it is missing. |

`~` means your user home folder. On a Mac that is usually `/Users/yourname`.

Cleaned transcripts and reports are saved only where you choose with **Save**. The program does not change the original transcript file.

## License

MIT License. Made by David Scott Warner.

The full license text is in the file `LICENSE`.
