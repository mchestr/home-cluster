#!/usr/bin/perl
# Strips terminal escapes and drops lines repeated within 10 minutes.
use strict;
use warnings;

my $window = 600;       # seconds a line stays suppressed
my $max_lines = 10000;  # cache limit; the oldest entries go first

$| = 1;
my %last_printed;
my $last_sweep = time;
while (my $line = <STDIN>) {
    $line =~ s/\e\[[0-9;?]*[A-Za-z]//g;    # cursor movement, clear screen
    $line =~ s/\e\]8;;[^\a]*\a//g;         # OSC 8 hyperlinks
    next if $line =~ /^\s*$/;
    my $now = time;
    # Drop expired entries once a window, so memory follows the window, not the pod's age.
    if ($now - $last_sweep >= $window) {
        delete @last_printed{ grep { $now - $last_printed{$_} >= $window } keys %last_printed };
        $last_sweep = $now;
    }
    next if exists $last_printed{$line} && $now - $last_printed{$line} < $window;
    if (!exists $last_printed{$line} && keys(%last_printed) >= $max_lines) {
        my @oldest = sort { $last_printed{$a} <=> $last_printed{$b} } keys %last_printed;
        delete @last_printed{ @oldest[0 .. $#oldest / 2] };
    }
    $last_printed{$line} = $now;
    print $line;
}
