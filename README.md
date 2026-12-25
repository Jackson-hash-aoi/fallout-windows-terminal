# Fallout 1 and 2 on Windows Terminal

Play the original Fallout and Fallout 2 on Windows Terminal, in full colour, with mouse, keyboard and sound. The real games run in a terminal tab or full screen, drawn with sixel graphics.

**[Website with more screenshots](https://jackson-hash-aoi.github.io/fallout-windows-terminal/)**

![Fallout 2 running in a Windows Terminal tab](docs/fallout2.png)

## What you need

- Windows 11 with [Windows Terminal](https://aka.ms/terminal) 1.22 or newer
- [Python](https://www.python.org/downloads/) 3.10 or newer
- Fallout 1 and/or Fallout 2, installed through Steam

The games are not included. Setup uses the copy that you own.

## Install

1. Click **Code → Download ZIP** and unzip it to a folder where it can stay.
2. Double-click `setup.cmd`.

Setup finds your Steam copies, downloads the [Fallout 1](https://github.com/alexbatalov/fallout1-ce) and [Fallout 2](https://github.com/alexbatalov/fallout2-ce) Community Edition engines from their official releases, and adds two Windows Terminal profiles. If you move the folder later, run `setup.cmd` again.

### If Windows shows a warning

Windows may say that it "protected your PC" when you open one of the `.cmd` files. It does that for files from the internet that have no paid signature. The files are plain text, so you can right-click them and choose **Edit** to see what they do. If you trust them, click **More info → Run anyway**.

If Smart App Control blocks them, that button is missing and the project will not run on your PC. Turning Smart App Control off just for this is not recommended.

## Play

Double-click `play-fallout1.cmd` or `play-fallout2.cmd`. You can also pick a "Fallout" profile from the menu next to Terminal's tabs.

- The controls are the same as in the original games.
- **F11** switches between full screen and a window.
- **Esc** in the main menu quits.
- Only one of the two games can run at a time.

## Your saves

Setup copies your existing saves into the `games` folder, and from then on the game uses that copy. Your Steam folders are never changed, so new saves do not show up in the Steam version, or the other way round. Running setup again does not overwrite anything.

## If something does not work

| Problem | What to do |
| --- | --- |
| "This terminal cannot show graphics" | Update Windows Terminal to 1.22 or newer. |
| "Fallout 1 is not installed in Steam" | Only Steam copies are found. Start the game once from Steam, then run `setup.cmd` again. |
| "The game closed right after starting" | Another Fallout is still open. Close it first. |
| "Smart App Control blocked ..." | Windows does not trust the engine's file on your PC. This project does not try to get around that. |

## How it works

The game runs in an invisible window. About 60 times a second its picture is read, and the parts that changed are sent to the terminal as [sixel graphics](https://en.wikipedia.org/wiki/Sixel). Keys and mouse go the other way.

| File | What it does |
| --- | --- |
| `play.py` | Starts a game and connects everything |
| `gamewindow.py` | Runs the invisible game, reads its picture and sends it input |
| `sixel.py` | Turns pictures into sixel updates |
| `fit.py` | Picks a game resolution that fills the terminal |
| `terminal.py` | Reads the console and finds the text area on the screen |
| `mouselayer.py` | Hides the Windows arrow over the game and catches clicks |
| `setup_games.py` | Prepares the game folders and Terminal profiles |

Run the tests with `.venv\Scripts\python.exe tests\test_sixel.py` and `.venv\Scripts\python.exe tests\test_input.py`.

## License

The code in this project is under the [MIT License](LICENSE). That does not cover the games, their artwork (including the screenshot above) or the engines, which have their own terms.

## Credits

The engines are the Fallout Community Edition projects by Alexander Batalov. Fallout belongs to its owners. This is an unofficial fan project.
