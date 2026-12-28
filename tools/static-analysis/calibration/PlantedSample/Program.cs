using Microsoft.EntityFrameworkCore;
using PlantedSample;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddControllers();
builder.Services.AddDbContext<Db>(o => o.UseNpgsql(builder.Configuration.GetConnectionString("db")));

// PLANT cors-any-origin
builder.Services.AddCors(o => o.AddDefaultPolicy(p => p.SetIsOriginAllowed(_ => true).AllowAnyHeader().AllowAnyMethod().AllowCredentials()));
// END

// PLANT cookie-insecure
builder.Services.AddAuthentication("c").AddCookie("c", o =>
{
    o.Cookie.HttpOnly = false;
    o.Cookie.SecurePolicy = CookieSecurePolicy.None;
});
// END

var app = builder.Build();
app.UseCors();
app.UseAuthentication();
app.MapControllers();
app.MapMinimalApi();
app.Run();
