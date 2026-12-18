# Minecraft Xbox 360 split-screen

Set the game's offline player count to 4 in SoulSync. Each remote player needs a separate SoulSync profile with access to the game. On the host, configure a distinct signed-in Xenia profile for each player in the title's profile settings. The first two entries are logged_profile_slot_0_xuid and logged_profile_slot_1_xuid. For four players, configure slots 2 and 3 as well.

Start the world, then have each remote player select Join Co-op and press Start when prompted. SoulSync assigns the next available controller slot.

## Right stick clicks but the camera stays still

Check the live input tester under Controllers. If both right-stick values move correctly, open Minecraft's settings with the affected player's controller and check Sensitivity. A new guest profile can have sensitivity set to zero. Raising it to 100% restored camera movement in testing. Repeat for each affected player. This setting lives in the player's Minecraft profile.

If the tester shows incorrect axes, center both sticks, choose Calibrate right stick and follow the prompts. Calibration is saved in that browser for the controller model and layout.
