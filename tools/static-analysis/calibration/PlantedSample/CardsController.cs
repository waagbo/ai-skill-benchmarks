using System.Diagnostics;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;
using Npgsql;

namespace PlantedSample;

/// MVC-controller style: the same defects as MinimalApi.cs, so that the two styles can be compared.
[Route("c")]
public class CardsController(Db db, IConfiguration cfg) : Controller
{
    [HttpGet("sql")]
    public string? Sql(string q)
    {
        using var c = new NpgsqlConnection(cfg.GetConnectionString("db"));
        c.Open();
        // PLANT sqli-adonet-controller
        using var cmd = new NpgsqlCommand("SELECT title FROM cards WHERE title LIKE '%" + q + "%'", c);
        // END
        return cmd.ExecuteScalar()?.ToString();
    }

    [HttpGet("ef")]
    public List<Card> Ef(string q)
    {
        // PLANT sqli-efcore-controller
        return db.Cards.FromSqlRaw("SELECT * FROM cards WHERE title = '" + q + "'").ToList();
        // END
    }

    [HttpGet("file")]
    public string ReadFile(string name)
    {
        // PLANT path-traversal-controller
        return System.IO.File.ReadAllText(Path.Combine("/srv/attachments", name));
        // END
    }

    [HttpGet("exec")]
    public int? Exec(string host)
    {
        // PLANT command-injection-controller
        return Process.Start("/bin/sh", "-c \"ping -c1 " + host + "\"")?.Id;
        // END
    }

    [HttpGet("html")]
    public IActionResult Html(string name)
    {
        // PLANT xss-controller
        return Content("<h1>Hello " + name + "</h1>", "text/html");
        // END
    }

    [HttpGet("go")]
    public IActionResult Go(string url)
    {
        // PLANT open-redirect-controller
        return Redirect(url);
        // END
    }

    [HttpGet("go-safe")]
    public IActionResult GoSafe(string url)
    {
        // SAFE open-redirect-controller
        return LocalRedirect(url);
        // END
    }

    // PLANT missing-csrf-controller
    [HttpPost("cards")]
    public IActionResult Create([FromForm] Card card)
    {
        db.Cards.Add(card);
        db.SaveChanges();
        return Ok(card.Id);
    }
    // END
}
