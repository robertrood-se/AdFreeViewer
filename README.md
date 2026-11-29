### Authors 
Rob Rood and Gemini

### Purpose
A quick webpage viewer that strips as many Ads as possible from any URL passed to it.
It also removes the Ads from pages clicked through the original URL.

### Features
publish.bat - a shell file that will likely need path changes to run on Windows, but works on MacOs. It builds the app binary and copies it to the Applications folder so it can be loaded from the bar.
update_easylist.bat - a shell file that will update the list of sites that are blocked from including Ads. This will get out of date quickly

### Things to know
publish.bat copies the list of blocked sites to the MacOs specific location that the OS allows for not triggering errors on page loads. This will likely need to be updated for Windows at some point
AdFreeViewer is written in Python, but only built and testing on Mac, so while in theory is should be platform agnostic, testing on other OS platforms is user dependant.
