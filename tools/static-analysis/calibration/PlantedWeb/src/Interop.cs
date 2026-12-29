using Microsoft.JSInterop;

public sealed class Interop(IJSRuntime js)
{
    // PLANT blazor-interop-eval
    public ValueTask SetRows(string json) => js.InvokeVoidAsync("eval", $"document.querySelector('data-table').rows = {json}");
    // END

    // SAFE blazor-interop-module
    public async Task SetRowsSafely(object[] rows)
    {
        var module = await js.InvokeAsync<IJSObjectReference>("import", "./_content/Table/interop.js");
        await module.InvokeVoidAsync("setRows", rows);
    }
    // END
}
