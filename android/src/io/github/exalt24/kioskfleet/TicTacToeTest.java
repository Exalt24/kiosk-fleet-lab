package io.github.exalt24.kioskfleet;

import java.util.Random;

/** Host-side test (plain JDK): java TicTacToeTest. Not packaged into the APK. */
public final class TicTacToeTest {
    static int failed = 0;

    static void check(boolean ok, String what) {
        if (!ok) { failed++; System.out.println("FAIL " + what); }
    }

    static char[] board(String s) { return s.replace('.', ' ').toCharArray(); }

    static char[] withMove(char[] b, int m) {
        char[] t = b.clone();
        t[m] = 'O';
        return t;
    }

    public static void main(String[] args) {
        Random rnd = new Random(7);
        check(TicTacToe.winner(board("XXX......")) == 'X', "top row is a win");
        check(TicTacToe.winner(board("O..O..O..")) == 'O', "left column is a win");
        check(TicTacToe.winner(board("X...X...X")) == 'X', "diagonal is a win");
        check(TicTacToe.winner(board("XOXOXOOXO")) == ' ', "a full board with no line has no winner");
        check(TicTacToe.full(board("XOXOXOOXO")) && !TicTacToe.full(board("XOXOXOOX.")), "full board detection");
        check(TicTacToe.computerMove(board("OO.XX...."), rnd) == 2, "takes its own win before blocking");
        check(TicTacToe.computerMove(board("XX.O....."), rnd) == 2, "blocks the customer's win");
        check(TicTacToe.computerMove(board("X........"), rnd) == 4, "takes the centre when nothing is urgent");
        for (int n = 0; n < 5000; n++) { // random boards: it never picks a taken cell and always takes a win that exists
            char[] b = new char[9];
            for (int i = 0; i < 9; i++) b[i] = " XO".charAt(rnd.nextInt(3));
            if (TicTacToe.winner(b) != ' ' || TicTacToe.full(b)) continue;
            int m = TicTacToe.computerMove(b.clone(), rnd);
            check(m >= 0 && m < 9 && b[m] == ' ', "move on a free cell: " + new String(b));
            for (int i = 0; i < 9; i++) {
                if (b[i] != ' ') continue;
                if (TicTacToe.winner(withMove(b, i)) == 'O') {
                    check(TicTacToe.winner(withMove(b, m)) == 'O', "wins when it can: " + new String(b));
                    break;
                }
            }
        }
        System.out.println(failed == 0 ? "tic-tac-toe: all checks passed" : failed + " failed");
        if (failed > 0) System.exit(1);
    }
}
