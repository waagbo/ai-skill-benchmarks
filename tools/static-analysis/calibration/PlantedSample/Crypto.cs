using System.Security.Cryptography;
using System.Text;
using System.Xml;
using Newtonsoft.Json;

namespace PlantedSample;

public static class Crypto
{
    // PLANT hardcoded-credential
    private const string ConnectionString = "Host=db;Username=admin;Password=Sup3rS3cret!;Database=board";
    private static readonly string ApiPassword = "Sup3rS3cret!";
    // END

    public static string Describe() => ConnectionString.Length + ApiPassword;

    // PLANT weak-password-hash
    public static string Hash(string password) => Convert.ToHexString(MD5.HashData(Encoding.UTF8.GetBytes(password)));
    // END

    // SAFE weak-password-hash
    public static byte[] SafeHash(string password, byte[] salt) =>
        Rfc2898DeriveBytes.Pbkdf2(password, salt, 600_000, HashAlgorithmName.SHA256, 32);
    // END

    // PLANT insecure-random
    public static string InviteToken() => new Random().Next().ToString("x8");
    // END

    // SAFE insecure-random
    public static string SafeInviteToken() => RandomNumberGenerator.GetHexString(32);
    // END

    // PLANT tls-validation-disabled
    public static HttpClient Client() => new(new HttpClientHandler { ServerCertificateCustomValidationCallback = (_, _, _, _) => true });
    // END

    // PLANT unsafe-deserialization
    public static object? Load(string json) =>
        JsonConvert.DeserializeObject(json, new JsonSerializerSettings { TypeNameHandling = TypeNameHandling.All });
    // END

    // PLANT xxe
    public static XmlReader Xml(Stream s) =>
        XmlReader.Create(s, new XmlReaderSettings { DtdProcessing = DtdProcessing.Parse, XmlResolver = new XmlUrlResolver() });
    // END
}
