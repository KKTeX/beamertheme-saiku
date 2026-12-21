-- Only control the uniquely named scratch presentation made by record.py.
on run argv
    set cmdName to item 1 of argv
    set nm to item 2 of argv
    set f to POSIX file (item 3 of argv)
    if nm does not start with "SAIKUProbe-" then error "Not a test presentation"
    tell application "Microsoft PowerPoint"
        if cmdName is "open" then
            if (count slide show windows) > 0 then error "Another show is running"
            if exists presentation nm then error "Test name in use"
            open f
            set d to presentation nm
            try
                set s to slide show settings of d
                set show type of s to slide show type window
                set show with presenter of s to false
                set win to run slide show s
                return {name of presentation of win, version}
            on error reason number errCode
                close d saving no
                error reason number errCode
            end try
        else if cmdName is "advance" then
            if (count slide show windows) is not 1 then error "Expected a single test show"
            if name of presentation of slide show window 1 is not nm then error "Not the test show"
            go to next slide (slideshow view of slide show window 1)
        else if cmdName is "close" then
            if (count slide show windows) = 1 then
                if name of presentation of slide show window 1 is nm then exit slide show (slideshow view of slide show window 1)
            end if
            delay 0.2
            if exists presentation nm then close presentation nm saving no
        end if
    end tell
end run
