package io.github.exalt24.kioskfleet;

import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.List;

/** Host-side test (plain JDK, no Android): java ScheduleTest ../fixtures/schedule_cases.tsv. Not packaged into the APK. */
public final class ScheduleTest {
    public static void main(String[] args) throws Exception {
        List<String> lines = Files.readAllLines(Paths.get(args[0]));
        int ran = 0, failed = 0;
        for (String line : lines) {
            if (line.isEmpty()) continue;
            String[] f = line.split("\t");
            boolean got = Schedule.active(Long.parseLong(f[1]), Long.parseLong(f[2]), Integer.parseInt(f[3]),
                    Integer.parseInt(f[4]), Integer.parseInt(f[5]), Long.parseLong(f[6]), Integer.parseInt(f[7]));
            boolean want = f[8].equals("1");
            ran++;
            if (got != want) { failed++; System.out.println("FAIL " + f[0] + ": got " + got + ", want " + want); }
        }
        System.out.println(ran + " cases, " + failed + " failed");
        if (failed > 0 || ran < 20) System.exit(1);
    }
}
