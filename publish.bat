pyinstaller --windowed --noconfirm --add-data "easylist.txt:." --name "AdFreeViewer" ad_free_viewer.py
rm -rf /Applications/AdFreeViewer.app
cp -R dist/AdFreeViewer.app /Applications/
xattr -cr /Applications/AdFreeViewer.app