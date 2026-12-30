#!/usr/bin/perl
# AGENTS.md rule 18 for dev/check-repo.sh: a source file written by hand has at
# most $LIMIT lines. dev/file-size-exceptions.txt names the files that were
# longer when the rule came, each with the lines it has now. That number is the
# file's own limit, so it goes down with the file and never up.
#
#   perl dev/lib/check-file-size.pl <exceptions> <file>...
#
# It counts files with one of the extensions in $SOURCE and scripts without an
# extension. It skips tests and their fixtures, vendored code, and what is not
# source, such as Markdown, JSON, YAML, lock files, and TLA+ models.
#
# Prints one problem per line and exits 0; check-repo.sh counts the lines.
use strict;
use warnings;

# 95 of 100 source files were shorter when the rule came, and half of them had
# at most 105 lines.
my $LIMIT = 800;
my $RULE = '(AGENTS.md rule 18)';
my $SPLIT = 'Move each role in it, such as the config, the GitHub calls, or the state files, to a file of its own beside it, '
  . 'and change the callers';
my $SOURCE = qr{\.(?:py|sh|awk|pl|blood|[cm]?[jt]s|[jt]sx|css|html)$};
my $EXEMPT = qr{(?:^|/)(?:test|tests|fixtures|vendor)/|(?:^|/)dev/test-[^/]*$|\.test\.[^/.]+$};

# count_lines($file): the lines of a source file, or undef for another file.
sub count_lines {
  my ($file) = @_;
  return undef if $file =~ $EXEMPT;
  my $by_name = $file =~ $SOURCE;
  return undef if !$by_name && $file =~ m{\.[^/]*$};
  open my $fh, '<:raw', $file or die "check-file-size: cannot read $file: $!\n";
  my $first = <$fh> // '';
  return undef if !$by_name && $first !~ /^#!/;
  1 while <$fh>;
  return $.;
}

my ($exceptions, @files) = @ARGV;
my %lines;
for my $file (@files) {
  my $count = count_lines($file);
  $lines{$file} = $count if defined $count;
}

my %allowed;
open my $list, '<', $exceptions or die "check-file-size: cannot read $exceptions: $!\n";
while (my $entry = <$list>) {
  next if $entry =~ /^\s*(?:#|$)/;
  my $at = "$exceptions:$.";
  my ($file, $allowed) = $entry =~ /^(\S.*?) \| (\d+)\s*$/;
  if (!defined $file) {
    print "$at is not '<path> | <lines>'. Write it so $RULE.\n";
    next;
  }
  if (exists $allowed{$file}) {
    print "$at names $file a second time. Delete one of the two entries $RULE.\n";
    next;
  }
  $allowed{$file} = $allowed;
  my $count = $lines{$file};
  if (!defined $count) {
    print "$at names $file, which is not a source file here. Delete the entry $RULE.\n";
  } elsif ($count <= $LIMIT) {
    print "$at names $file, which has $count lines now, within the limit of $LIMIT. Delete the entry $RULE.\n";
  } elsif ($count > $allowed) {
    print "$file has $count lines, more than the $allowed it may have by $at. Leave the number as it is. $SPLIT, "
      . "or at least put what you add in one $RULE.\n";
  } elsif ($count < $allowed) {
    print "$at allows $file $allowed lines, and it has $count now. Write $count there, so that it does not grow back $RULE.\n";
  }
}
close $list;

for my $file (@files) {
  next if !defined $lines{$file} || $lines{$file} <= $LIMIT || exists $allowed{$file};
  print "$file has $lines{$file} lines, over the limit of $LIMIT. $SPLIT. $exceptions takes no new file $RULE.\n";
}
