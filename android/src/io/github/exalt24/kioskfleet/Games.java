package io.github.exalt24.kioskfleet;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Handler;
import android.os.Looper;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Random;

/** The two games a table can play. Pure Java on plain views, so they work with the network down. */
final class Games {
    private Games() { }

    /** Three in a row: the customer is X and moves first, the tablet plays O (wins, blocks, centre, then any cell). */
    static final int[][] LINES = {{0, 1, 2}, {3, 4, 5}, {6, 7, 8}, {0, 3, 6}, {1, 4, 7}, {2, 5, 8}, {0, 4, 8}, {2, 4, 6}};

    static char winner(char[] b) {
        for (int[] l : LINES) if (b[l[0]] != ' ' && b[l[0]] == b[l[1]] && b[l[1]] == b[l[2]]) return b[l[0]];
        return ' ';
    }

    static boolean full(char[] b) {
        for (char c : b) if (c == ' ') return false;
        return true;
    }

    static int computerMove(char[] b, Random rnd) {
        for (char who : new char[]{'O', 'X'}) { // first win, then block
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

    private static LinearLayout column(Context c) {
        LinearLayout v = new LinearLayout(c);
        v.setOrientation(LinearLayout.VERTICAL);
        v.setGravity(Gravity.CENTER);
        return v;
    }

    private static TextView label(Context c, String t, int sp) {
        TextView v = new TextView(c);
        v.setText(t);
        v.setTextColor(Color.WHITE);
        v.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        v.setGravity(Gravity.CENTER);
        return v;
    }

    private static Button cell(Context c, int px) {
        Button b = new Button(c);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 28);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setMinWidth(0);
        b.setMinHeight(0);
        b.setPadding(0, 0, 0, 0);
        b.setLayoutParams(new LinearLayout.LayoutParams(px, px));
        return b;
    }

    static View ticTacToe(Context c, int cellPx, Runnable onAgain) {
        final char[] board = "         ".toCharArray();
        final Button[] cells = new Button[9];
        final TextView msg = label(c, "Your move", 22);
        msg.setContentDescription("game status");
        LinearLayout root = column(c);
        root.addView(msg);
        for (int r = 0; r < 3; r++) {
            LinearLayout row = new LinearLayout(c);
            row.setGravity(Gravity.CENTER);
            for (int k = 0; k < 3; k++) {
                final int i = r * 3 + k;
                Button b = cell(c, cellPx);
                b.setContentDescription("cell " + (i + 1));
                b.setOnClickListener(v -> {
                    if (board[i] != ' ' || winner(board) != ' ' || full(board)) return;
                    board[i] = 'X';
                    b.setText("X");
                    if (winner(board) == 'X') { msg.setText("You win"); return; }
                    if (full(board)) { msg.setText("A draw"); return; }
                    int m = computerMove(board, new Random());
                    board[m] = 'O';
                    cells[m].setText("O");
                    msg.setText(winner(board) == 'O' ? "The tablet wins" : full(board) ? "A draw" : "Your move");
                });
                cells[i] = b;
                row.addView(b);
            }
            root.addView(row);
        }
        Button again = new Button(c);
        again.setAllCaps(false);
        again.setText("New game");
        again.setOnClickListener(v -> onAgain.run());
        root.addView(again);
        return root;
    }

    /** Twelve cards, six pairs. A mismatched pair turns back after a moment. */
    static View memory(Context c, int cellPx, Runnable onAgain) {
        final String[] faces = {"A", "A", "B", "B", "C", "C", "D", "D", "E", "E", "F", "F"};
        List<String> deck = new ArrayList<>();
        Collections.addAll(deck, faces);
        Collections.shuffle(deck, new Random());
        final Button[] cards = new Button[12];
        final boolean[] matched = new boolean[12];
        final int[] first = {-1};
        final boolean[] busy = {false};
        final int[] pairs = {0};
        final Handler h = new Handler(Looper.getMainLooper());
        final TextView msg = label(c, "Find the pairs", 22);
        msg.setContentDescription("game status");
        LinearLayout root = column(c);
        root.addView(msg);
        for (int r = 0; r < 3; r++) {
            LinearLayout row = new LinearLayout(c);
            row.setGravity(Gravity.CENTER);
            for (int k = 0; k < 4; k++) {
                final int i = r * 4 + k;
                Button b = cell(c, cellPx);
                b.setText("?");
                b.setContentDescription("card " + (i + 1));
                b.setOnClickListener(v -> {
                    if (busy[0] || matched[i] || first[0] == i) return;
                    b.setText(deck.get(i));
                    if (first[0] < 0) { first[0] = i; return; }
                    final int a = first[0];
                    first[0] = -1;
                    if (deck.get(a).equals(deck.get(i))) {
                        matched[a] = matched[i] = true;
                        if (++pairs[0] == 6) msg.setText("All pairs found");
                    } else {
                        busy[0] = true;
                        h.postDelayed(() -> { cards[a].setText("?"); b.setText("?"); busy[0] = false; }, 900);
                    }
                });
                cards[i] = b;
                row.addView(b);
            }
            root.addView(row);
        }
        Button again = new Button(c);
        again.setAllCaps(false);
        again.setText("New game");
        again.setOnClickListener(v -> onAgain.run());
        root.addView(again);
        return root;
    }
}
