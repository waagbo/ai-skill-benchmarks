using Microsoft.EntityFrameworkCore;

namespace PlantedSample;

public class Card
{
    public int Id { get; set; }
    public int BoardId { get; set; }
    public string Title { get; set; } = "";
}

public class Member
{
    public int Id { get; set; }
    public int BoardId { get; set; }
    public string UserName { get; set; } = "";
}

public class Db(DbContextOptions<Db> options) : DbContext(options)
{
    public DbSet<Card> Cards => Set<Card>();
    public DbSet<Member> Members => Set<Member>();
}
