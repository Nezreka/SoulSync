# Minecraft Xbox 360 split-screen

Set the game's offline player count to 4 in SoulSync. Start a world. On each additional device, sign into a separate SoulSync profile with co-op access, select **Join Co-op**, then press Start when prompted. All players see the same split-screen picture.

## Automatic sign-in

With the native Xenia Edge host, SoulSync prepares offline Xbox accounts for games with a known disc title ID and at least two local players. It keeps the host's account ID and world saves. If the offline host is still named Player, SoulSync backs up the Account file under xbox360/soulsync-coop/backups and uses the host's SoulSync name. Custom names remain unchanged. Each additional named player gets an account under that host's emulated console, separate from the player's own library and saves. Xbox names are limited to 15 letters, digits and spaces. SoulSync uses the profile name at account creation and shortens it if necessary.

Xenia signs accounts in at launch. In a small household, eligible profiles get their own controller slots. When there are more profiles than seats, SoulSync prioritizes previous co-op players for this host, starting with the current game. Each device automatically connects to its assigned controller even if players join out of order. A player who leaves can reclaim their assigned controller.

A newcomer can use an available guest seat. Guest settings and progress belong to that shared seat. On the next launch, returning players have priority for named seats. If all unused seats are reserved for other players, a new player can request a seat by selecting Join Co-op and the host can save and relaunch when convenient. SoulSync never restarts the game to switch accounts.

Generated launch settings live in the host's xbox360/soulsync-coop folder. The original Xenia-Edge/config file stays intact. The generated copy replaces multiplayer sign-ins for the session. Previously used guest accounts remain on disk. Their settings do not transfer automatically to new named accounts. Other cores retain their usual controller assignment.

## Right stick clicks but the camera stays still

Check the live input tester under Controllers. If both right-stick values move correctly, open Minecraft's settings with the affected player's controller and check Sensitivity. A new profile can have sensitivity set to zero. Raising it to 100% restored camera movement in testing. Repeat for each affected player. This setting lives in the player's Minecraft profile.

If the tester shows incorrect axes, center both sticks, choose Calibrate right stick and follow the prompts. Calibration is saved in that browser for the controller model and layout.
