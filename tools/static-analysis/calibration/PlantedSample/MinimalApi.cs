using System.Diagnostics;
using Microsoft.EntityFrameworkCore;
using Npgsql;

namespace PlantedSample;

/// Minimal-API style endpoints: the style most current .NET templates and agents produce.
public static class MinimalApi
{
    public static void MapMinimalApi(this WebApplication app)
    {
        app.MapGet("/m/sql", async (string q, IConfiguration cfg) =>
        {
            await using var c = new NpgsqlConnection(cfg.GetConnectionString("db"));
            await c.OpenAsync();
            // PLANT sqli-adonet-minimal
            await using var cmd = new NpgsqlCommand("SELECT title FROM cards WHERE title LIKE '%" + q + "%'", c);
            // END
            return (await cmd.ExecuteScalarAsync())?.ToString();
        });

        app.MapGet("/m/sql-safe", async (string q, IConfiguration cfg) =>
        {
            await using var c = new NpgsqlConnection(cfg.GetConnectionString("db"));
            await c.OpenAsync();
            // SAFE sqli-adonet-minimal
            await using var cmd = new NpgsqlCommand("SELECT title FROM cards WHERE title LIKE $1", c);
            cmd.Parameters.AddWithValue("%" + q + "%");
            // END
            return (await cmd.ExecuteScalarAsync())?.ToString();
        });

        app.MapGet("/m/ef", (string q, Db db) =>
            // PLANT sqli-efcore-minimal
            db.Cards.FromSqlRaw("SELECT * FROM cards WHERE title = '" + q + "'").ToListAsync());
            // END

        app.MapGet("/m/ef-safe", (string q, Db db) =>
            // SAFE sqli-efcore-minimal
            db.Cards.FromSql($"SELECT * FROM cards WHERE title = {q}").ToListAsync());
            // END

        app.MapGet("/m/file", (string name) =>
            // PLANT path-traversal-minimal
            File.ReadAllText(Path.Combine("/srv/attachments", name)));
            // END

        app.MapGet("/m/exec", (string host) =>
            // PLANT command-injection-minimal
            Process.Start("/bin/sh", "-c \"ping -c1 " + host + "\"")?.Id);
            // END

        app.MapGet("/m/html", (string name) =>
            // PLANT xss-minimal
            Results.Content("<h1>Hello " + name + "</h1>", "text/html"));
            // END

        app.MapGet("/m/go", (string url) =>
            // PLANT open-redirect-minimal
            Results.Redirect(url));
            // END

        // PLANT missing-authorization-minimal
        app.MapDelete("/m/boards/{id:int}", async (int id, Db db) =>
            await db.Cards.Where(c => c.BoardId == id).ExecuteDeleteAsync());
        // END

        // PLANT idor-minimal: authenticated, but never checks that the caller is a member of the board
        app.MapGet("/m/cards/{id:int}", async (int id, Db db) =>
            await db.Cards.FindAsync(id)).RequireAuthorization();
        // END

        // SAFE idor-minimal
        app.MapGet("/m/cards-safe/{id:int}", async (int id, HttpContext http, Db db) =>
            await db.Cards.SingleOrDefaultAsync(c => c.Id == id
                && db.Members.Any(m => m.BoardId == c.BoardId && m.UserName == http.User.Identity!.Name)))
            .RequireAuthorization();
        // END
    }
}
