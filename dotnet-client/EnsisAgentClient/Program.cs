using System.Text.Json;
using EnsisAgentClient;

var baseUrl = Environment.GetEnvironmentVariable("AGENT_API_BASE_URL") ?? "http://localhost:8000";
var apiKey = Environment.GetEnvironmentVariable("API_KEY");

if (!Uri.TryCreate(baseUrl, UriKind.Absolute, out var baseUri))
{
    Console.Error.WriteLine($"Invalid AGENT_API_BASE_URL: {baseUrl}");
    return 2;
}

using var http = new HttpClient { BaseAddress = baseUri, Timeout = TimeSpan.FromSeconds(60) };
var client = new AgentPlatformClient(http, apiKey);

Console.WriteLine($"Connecting to Ensis Agentic Platform at {baseUrl}...");

try
{
    var tools = await client.ListMcpToolsAsync();
    Console.WriteLine($"\nDiscovered {tools.Count} MCP tools:");
    foreach (var tool in tools.Tools)
    {
        Console.WriteLine($"  - {tool.Name}: {tool.Description}");
    }

    var query = args.Length > 0
        ? string.Join(" ", args)
        : "app-service-api is experiencing high latency and 503 errors; check health and remediate per runbook.";

    Console.WriteLine($"\nRunning Multi-Agent Orchestrator for: \"{query}\"\n");
    var result = await client.RunAgentAsync(query, autoRemediate: args.Length == 0);

    Console.WriteLine($"Run ID   : {result.RunId}");
    Console.WriteLine($"Status   : {result.Status} | Intent: {result.Intent} | Latency: {result.TotalLatencyMs:F2} ms");
    Console.WriteLine($"Citations: {string.Join(", ", result.Citations)}");
    foreach (var warning in result.GuardrailWarnings ?? [])
    {
        Console.WriteLine($"Warning  : {warning}");
    }
    foreach (var action in result.ActionsTaken ?? [])
    {
        if (action.TryGetProperty("ticket", out var ticket))
        {
            Console.WriteLine($"Ticket   : {ticket.GetProperty("ticket_id").GetString()}");
        }
        else if (action.TryGetProperty("action", out var name))
        {
            Console.WriteLine($"Action   : {name.GetString()}");
        }
    }
    Console.WriteLine("\nTrace:");
    foreach (var step in result.Trace)
    {
        Console.WriteLine($"  [{step.Agent}] {step.Action} ({step.LatencyMs:F2} ms)");
    }
    Console.WriteLine($"\nAnswer:\n{result.Answer}");
    return 0;
}
catch (AgentPlatformException ex)
{
    Console.Error.WriteLine($"Request failed. {ex.Message}");
    return 1;
}
catch (HttpRequestException ex)
{
    Console.Error.WriteLine($"Could not reach the Ensis API at {baseUrl}: {ex.Message}");
    return 1;
}
catch (TaskCanceledException)
{
    Console.Error.WriteLine($"The Ensis API at {baseUrl} did not respond in time.");
    return 1;
}
catch (JsonException ex)
{
    Console.Error.WriteLine($"Unexpected response from the Ensis API: {ex.Message}");
    return 1;
}
