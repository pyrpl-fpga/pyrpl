# Write the timing margins and the FPGA resources of a build to a short text
# file. red_pitaya_vivado.tcl keeps the one of the last build of each profile in
# profiles/<profile>/build_report.txt, which is under version control; the full
# Vivado reports stay in the build folder.

# SHA-256 comes from the Tcl library bundled with Vivado.
if {[info exists ::env(XILINX_VIVADO)]} {
    lappend ::auto_path {*}[glob -nocomplain \
        [string map {\\ /} $::env(XILINX_VIVADO)]/tps/tcl/tcllib*]
}
package require sha256

namespace eval build_report {
    proc read_text {path} {
        set stream [open $path r]
        set text [read $stream]
        close $stream
        return $text
    }

    # Rows of a table of the timing summary, each split into words: the lines
    # between the underlined column titles and the next empty line.
    proc timing_table {text title} {
        set rows {}
        set state title
        foreach line [split $text \n] {
            if {$state eq "title"} {
                if {[string trim $line "| "] eq $title} { set state columns }
            } elseif {$state eq "columns"} {
                if {[regexp {^ *-+ +-} $line]} { set state rows }
            } elseif {[string trim $line] eq ""} {
                break
            } else {
                lappend rows [regexp -all -inline {\S+} $line]
            }
        }
        return $rows
    }

    # Worst path of the timing summary as {slack source destination}. kind is
    # the slack formula, which tells setup paths from hold paths.
    proc worst_path {text kind} {
        set worst {}
        set slack ""
        foreach line [split $text \n] {
            if {[regexp {^Slack \(\w+\) : +(-?[\d.]+)ns +\((.*)\)} $line -> value formula]} {
                set slack [expr {$formula eq $kind ? $value : ""}]
            } elseif {$slack ne "" && [regexp {^ +Source: +(\S+)} $line -> source]} {
                # the destination follows
            } elseif {$slack ne "" && [regexp {^ +Destination: +(\S+)} $line -> destination]} {
                if {$worst eq "" || $slack < [lindex $worst 0]} {
                    set worst [list $slack $source $destination]
                }
                set slack ""
            }
        }
        return $worst
    }

    # {used available percentage} of a row of the utilization report.
    proc resource {text name} {
        foreach line [split $text \n] {
            set cells [lmap cell [split $line |] { string trim $cell " *" }]
            if {[lindex $cells 1] eq $name} {
                return [list [lindex $cells 2] [lindex $cells 5] [lindex $cells 6]]
            }
        }
        error "No '$name' in the utilization report"
    }

    # Summarize the build of a profile in the folder build_dir.
    proc write {profile build_dir report_path} {
        set timing [read_text [file join $build_dir post_route_timing_summary.rpt]]
        set utilization [read_text [file join $build_dir post_route_util.rpt]]
        # publish_fpga_profile.py relies on the same sentence.
        set met [string match "*All user specified timing constraints are met.*" $timing]
        regexp {Tool Version : Vivado v\.(\S+)} $timing -> vivado
        regexp {Date +: \w+ (\w+ +\d+ [\d:]+ \d+)} $timing -> date
        set date [clock format [clock scan $date -format "%b %d %H:%M:%S %Y"] -format "%Y-%m-%d %H:%M"]
        set sha256 [::sha2::sha256 -hex -file [file join $build_dir red_pitaya.bin]]

        set lines {}
        lappend lines "Last build of the FPGA profile \"$profile\"" ""
        lappend lines "Date      $date, Vivado $vivado"
        lappend lines "SHA-256   $sha256"
        lappend lines "Timing    [expr {$met ? "all constraints are met" : "CONSTRAINTS ARE NOT MET"}]" ""

        lappend lines [format "%-32s %10s %16s %18s" "Timing margin" "worst (ns)" "violations (ns)" "failing endpoints"]
        set row [lindex [timing_table $timing "Design Timing Summary"] 0]
        foreach {check first} {Setup 0 Hold 4 "Pulse width" 8} {
            lassign [lrange $row $first $first+3] worst total failing endpoints
            lappend lines [format "%-32s %10s %16s %18s" $check $worst $total "$failing / $endpoints"]
        }

        lappend lines "" [format "%-32s %10s %16s %18s" "Worst margin by clock" "MHz" "setup (ns)" "hold (ns)"]
        foreach row [timing_table $timing "Clock Summary"] {
            dict set frequency [lindex $row 0] [format %g [lindex $row 4]]
        }
        foreach row [timing_table $timing "Intra Clock Table"] {
            # The clocks without paths only have a pulse width.
            if {[llength $row] == 13} {
                set clock [lindex $row 0]
                lappend lines [format "%-32s %10s %16s %18s" $clock \
                    [dict get $frequency $clock] [lindex $row 1] [lindex $row 5]]
            }
        }
        foreach row [timing_table $timing "Inter Clock Table"] {
            lappend lines [format "%-32s %10s %16s %18s" \
                "[lindex $row 0] > [lindex $row 1]" "" [lindex $row 2] [lindex $row 6]]
        }

        lappend lines "" "Worst paths"
        foreach {check kind} {
            Setup "required time - arrival time"
            Hold  "arrival time - required time"
        } {
            lassign [worst_path $timing $kind] slack source destination
            lappend lines [format "%-6s from %s" $check $source] [format "%-6s to   %s" "" $destination]
        }

        lappend lines "" [format "%-32s %10s %16s %18s" "Resources" "used" "available" "used (%)"]
        foreach {label name} {
            Slices       "Slice"
            LUTs         "Slice LUTs"
            Registers    "Slice Registers"
            "Block RAMs" "Block RAM Tile"
            DSPs         "DSPs"
        } {
            lassign [resource $utilization $name] used available percentage
            lappend lines [format "%-32s %10s %16s %18.1f" $label $used $available $percentage]
        }

        set stream [open $report_path w]
        puts $stream [join $lines \n]
        close $stream
    }
}
