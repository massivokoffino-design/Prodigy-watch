// Prodigy ranks for a lot of rating points at once (see ranks.py).
// Events are sorted by day, then peaks before questions. A peak adds one to every
// score in [lo, hi) for ages from `age` on; a question reads its score at its age.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int32_t age, lo, hi, q; } ev;     // q < 0: a peak; else the number of the question (score in lo)
static int32_t *tree, V;
static ev *tmp;

static void add(int32_t i, int32_t n) { for (i++; i <= V; i += i & -i) tree[i] += n; }
static int32_t get(int32_t i) { int32_t s = 0; for (i++; i > 0; i -= i & -i) s += tree[i]; return s; }

static void solve(ev *e, int64_t n, int32_t *out) {
    if (n < 2) return;
    int64_t m = n / 2, i = 0, j, k = 0;
    solve(e, m, out); solve(e + m, n - m, out);
    // both halves are now sorted by age: peaks on the left against questions on the right
    for (j = m; j < n; j++) {
        if (e[j].q < 0) continue;
        for (; i < m && e[i].age <= e[j].age; i++) if (e[i].q < 0) { add(e[i].lo, 1); add(e[i].hi, -1); }
        out[e[j].q] += get(e[j].lo);
    }
    while (i-- > 0) if (e[i].q < 0) { add(e[i].lo, -1); add(e[i].hi, 1); }
    for (i = 0, j = m; i < m || j < n;) tmp[k++] = j >= n || (i < m && e[i].age <= e[j].age) ? e[i++] : e[j++];
    memcpy(e, tmp, n * sizeof(ev));
}

int count_above(ev *e, int64_t n, int32_t scores, int32_t *out) {
    V = scores + 2;
    tree = calloc(V + 1, sizeof(int32_t)); tmp = malloc((n + 1) * sizeof(ev));
    if (!tree || !tmp) return 1;
    solve(e, n, out);
    free(tree); free(tmp);
    return 0;
}
