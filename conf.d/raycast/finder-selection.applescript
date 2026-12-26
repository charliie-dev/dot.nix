tell application "Finder" to set picked to selection as alias list
set out to ""
repeat with f in picked
	set out to out & POSIX path of f & linefeed
end repeat
return out
