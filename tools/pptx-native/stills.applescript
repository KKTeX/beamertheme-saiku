-- Show one uniquely named scratch deck in a window. Never touch another presentation.
on run argv
    set cmdName to item 1 of argv
    set nm to item 2 of argv
    -- Build the file reference here. Inside "tell" it becomes a bare path,
    -- and the sandboxed app stops at a file access dialog.
    if cmdName is "open" then set f to POSIX file (item 3 of argv)
    if nm does not start with "SAIKUProbe-" then error "Not a test presentation"
    with timeout of 15 seconds
        tell application "Microsoft PowerPoint"
            if cmdName is "open" then
                if (count slide show windows) > 0 then error "Another show is running"
                if exists presentation nm then error "Test name in use"
                open f
                set s to slide show settings of presentation nm
                set show type of s to slide show type window
                set show with presenter of s to false
                set advance mode of s to slide show advance manual advance
                run slide show s
                return count of slides of presentation nm
            else if cmdName is "close" then
                if (count slide show windows) = 1 then
                    if name of presentation of slide show window 1 is nm then exit slide show (slideshow view of slide show window 1)
                end if
                delay 0.2
                if exists presentation nm then close presentation nm saving no
            else
                if name of presentation of slide show window 1 is not nm then error "Not the test show"
                go to next slide (slideshow view of slide show window 1)
            end if
        end tell
    end timeout
end run
