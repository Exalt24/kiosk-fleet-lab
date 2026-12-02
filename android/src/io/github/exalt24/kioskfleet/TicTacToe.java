package io.github.exalt24.kioskfleet;

import java.util.ArrayList;
import java.util.List;
import java.util.Random;

/** The rules and the computer's moves for tic-tac-toe. No Android classes, so it runs under a plain JDK in a test. */
final class TicTacToe {
    private TicTacToe() { }

    static final int[][] LINES = {{0, 1, 2}, {3, 4, 5}, {6, 7, 8}, {0, 3, 6}, {1, 4, 7}, {2, 5, 8}, {0, 4, 8}, {2, 4, 6}};

    static char winner(char[] b) {
        for (int[] l : LINES) if (b[l[0]] != ' ' && b[l[0]] == b[l[1]] && b[l[1]] == b[l[2]]) return b[l[0]];
        return ' ';
    }

    static boolean full(char[] b) {
        for (char c : b) if (c == ' ') return false;
        return true;
    }

    /** The customer is X and moves first; the tablet plays O: win if it can, else block, else the centre, else any free cell. */
    static int computerMove(char[] b, Random rnd) {
        for (char who : new char[]{'O', 'X'}) {
            for (int i = 0; i < 9; i++) {
                if (b[i] != ' ') continue;
                b[i] = who;
                boolean w = winner(b) == who;
                b[i] = ' ';
                if (w) return i;
            }
        }
        if (b[4] == ' ') return 4;
        List<Integer> free = new ArrayList<>();
        for (int i = 0; i < 9; i++) if (b[i] == ' ') free.add(i);
        return free.get(rnd.nextInt(free.size()));
    }
}
