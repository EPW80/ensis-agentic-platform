using System.Net.Http.Json;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace EnsisAgentClient;

public sealed record AgentRunRequest(
    [property: JsonPropertyName("query")] string Query,
    [property: JsonPropertyName("auto_remediate")] bool AutoRemediate = false
);

public sealed record AgentStepDto(
    [property: JsonPropertyName("agent")] string Agent,
    [property: JsonPropertyName("action")] string Action,
    [property: JsonPropertyName("latency_ms")] double LatencyMs
);

public sealed record AgentRunResponse(
    [property: JsonPropertyName("run_id")] string RunId,
    [property: JsonPropertyName("status")] string Status,
    [property: JsonPropertyName("intent")] string Intent,
    [property: JsonPropertyName("answer")] string Answer,
    [property: JsonPropertyName("citations")] IReadOnlyList<string> Citations,
    [property: JsonPropertyName("provider")] string Provider,
    [property: JsonPropertyName("total_latency_ms")] double TotalLatencyMs,
    [property: JsonPropertyName("trace")] IReadOnlyList<AgentStepDto> Trace,
    [property: JsonPropertyName("actions_taken")] IReadOnlyList<JsonElement>? ActionsTaken = null,
    [property: JsonPropertyName("guardrail_warnings")] IReadOnlyList<string>? GuardrailWarnings = null
);

public sealed class AgentPlatformException(int statusCode, string body)
    : HttpRequestException($"Ensis API returned {statusCode}: {body}", null, (System.Net.HttpStatusCode)statusCode)
{
    public string ResponseBody { get; } = body;
}

public sealed record McpToolDto(
    [property: JsonPropertyName("name")] string Name,
    [property: JsonPropertyName("description")] string Description
);

public sealed record McpToolsResponse(
    [property: JsonPropertyName("count")] int Count,
    [property: JsonPropertyName("tools")] IReadOnlyList<McpToolDto> Tools
);

/// <summary>
/// Typed .NET 8 client SDK for integrating C# microservices with the Ensis Multi-Agent Platform.
/// </summary>
public sealed class AgentPlatformClient
{
    private readonly HttpClient _http;
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web);

    public AgentPlatformClient(HttpClient httpClient, string? apiKey = null)
    {
        _http = httpClient;
        if (!string.IsNullOrWhiteSpace(apiKey))
        {
            _http.DefaultRequestHeaders.Add("X-API-Key", apiKey);
        }
    }

    public async Task<McpToolsResponse> ListMcpToolsAsync(CancellationToken ct = default)
    {
        using var response = await _http.GetAsync("/api/v1/mcp/tools", ct);
        return await ReadAsync<McpToolsResponse>(response, "/api/v1/mcp/tools", ct);
    }

    public async Task<AgentRunResponse> RunAgentAsync(
        string query,
        bool autoRemediate = false,
        CancellationToken ct = default)
    {
        var payload = new AgentRunRequest(query, autoRemediate);
        using var response = await _http.PostAsJsonAsync("/api/v1/agent/run", payload, JsonOptions, ct);
        return await ReadAsync<AgentRunResponse>(response, "/api/v1/agent/run", ct);
    }

    private static async Task<T> ReadAsync<T>(HttpResponseMessage response, string path, CancellationToken ct)
    {
        if (!response.IsSuccessStatusCode)
        {
            var body = await response.Content.ReadAsStringAsync(ct);
            throw new AgentPlatformException((int)response.StatusCode, body);
        }
        var result = await response.Content.ReadFromJsonAsync<T>(JsonOptions, ct);
        return result ?? throw new InvalidOperationException($"Empty response from {path}");
    }
}
