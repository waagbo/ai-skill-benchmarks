namespace PlantedSample;

public static class Quality
{
    // PLANT high-complexity
    public static int Route(string kind, int a, int b, bool admin, bool archived)
    {
        var r = 0;
        if (kind == "move") { if (a > b) { if (admin) r = 1; else if (archived) r = 2; else r = 3; } else if (a == b) r = 4; else { for (var i = 0; i < b; i++) { if (i % 2 == 0 && admin || archived) r += i; else if (i % 3 == 0) r -= i; } } }
        else if (kind == "copy") { while (a-- > 0) { if (a == b || admin && !archived) { r++; if (r > 10) break; } } }
        else if (kind == "archive") { r = admin ? archived ? 1 : 2 : archived ? 3 : 4; }
        else if (kind == "delete") { if (!admin) return -1; if (archived) return 0; foreach (var c in kind) if (c == 'd' || c == 'e') r++; }
        else r = -2;
        return r;
    }
    // END

    // PLANT swallowed-exception
    public static void Quiet(Action a)
    {
        try { a(); } catch (Exception) { }
    }
    // END

    // PLANT async-void
    public static async void Fire(Task t) => await t;
    // END

    // PLANT sync-over-async
    public static string Block(Task<string> t) => t.Result;
    // END
}
