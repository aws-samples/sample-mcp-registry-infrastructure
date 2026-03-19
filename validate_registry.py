#!/usr/bin/env python3
"""Validate mcp-registry.json against the MCP registry JSON schema."""

import json
import sys

try:
    from jsonschema import validate, ValidationError
except ImportError:
    print("ERROR: jsonschema not installed. Install it with: uv add --dev jsonschema")
    print("       Or run this script via deploy.sh which handles the dependency automatically.")
    sys.exit(1)

# MCP Registry JSON Schema
SCHEMA = {
    "$schema": "https://json-schema.org/draft-07/schema",
    "properties": {
        "servers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "server": {"$ref": "#/definitions/ServerDetail"}
                },
                "required": ["server"]
            }
        }
    },
    "definitions": {
        "ServerDetail": {
            "properties": {
                "name": {
                    "description": "Server name. Must be unique within a given registry file.",
                    "example": "weather-mcp",
                    "maxLength": 200,
                    "minLength": 3,
                    "pattern": "^[a-zA-Z0-9._-]+$",
                    "type": "string"
                },
                "title": {
                    "description": "Optional human-readable title or display name for the MCP server.",
                    "example": "Weather API",
                    "maxLength": 100,
                    "minLength": 1,
                    "type": "string"
                },
                "description": {
                    "description": "Clear human-readable explanation of server functionality.",
                    "example": "MCP server providing weather data and forecasts via OpenWeatherMap API",
                    "maxLength": 100,
                    "minLength": 1,
                    "type": "string"
                },
                "version": {
                    "description": "Version string for this server. SHOULD follow semantic versioning.",
                    "example": "1.0.2",
                    "maxLength": 255,
                    "type": "string"
                },
                "packages": {
                    "items": {"$ref": "#/definitions/Package"},
                    "type": "array"
                },
                "remotes": {
                    "items": {
                        "anyOf": [
                            {"$ref": "#/definitions/StreamableHttpTransport"},
                            {"$ref": "#/definitions/SseTransport"}
                        ]
                    },
                    "type": "array"
                }
            },
            "required": ["name", "description", "version"],
            "type": "object"
        },
        "Package": {
            "properties": {
                "registryType": {
                    "description": "Registry type indicating how to download packages",
                    "enum": ["npm", "pypi", "oci"],
                    "type": "string"
                },
                "registryBaseUrl": {
                    "description": "Base URL of the package registry",
                    "format": "uri",
                    "type": "string"
                },
                "identifier": {
                    "description": "Package identifier",
                    "type": "string"
                },
                "transport": {
                    "anyOf": [
                        {"$ref": "#/definitions/StdioTransport"},
                        {"$ref": "#/definitions/StreamableHttpTransport"},
                        {"$ref": "#/definitions/SseTransport"}
                    ],
                    "description": "Transport protocol configuration for the package"
                },
                "runtimeArguments": {
                    "description": "Arguments to be passed to the package's runtime command.",
                    "items": {"$ref": "#/definitions/PositionalArgument"},
                    "type": "array"
                },
                "packageArguments": {
                    "description": "Arguments to be passed to the package's binary.",
                    "items": {"$ref": "#/definitions/PositionalArgument"},
                    "type": "array"
                },
                "environmentVariables": {
                    "description": "Environment variables to be set when running the package.",
                    "items": {"$ref": "#/definitions/KeyValueInput"},
                    "type": "array"
                }
            },
            "required": ["registryType", "identifier", "transport"],
            "type": "object"
        },
        "StdioTransport": {
            "properties": {
                "type": {
                    "description": "Transport type",
                    "enum": ["stdio"],
                    "type": "string"
                }
            },
            "required": ["type"],
            "type": "object"
        },
        "StreamableHttpTransport": {
            "properties": {
                "type": {
                    "description": "Transport type",
                    "enum": ["streamable-http"],
                    "type": "string"
                },
                "url": {
                    "description": "URL template for the streamable-http transport.",
                    "type": "string"
                },
                "headers": {
                    "description": "HTTP headers to include",
                    "items": {"$ref": "#/definitions/KeyValueInput"},
                    "type": "array"
                }
            },
            "required": ["type", "url"],
            "type": "object"
        },
        "SseTransport": {
            "properties": {
                "type": {
                    "description": "Transport type",
                    "enum": ["sse"],
                    "type": "string"
                },
                "url": {
                    "description": "Server-Sent Events endpoint URL",
                    "format": "uri",
                    "type": "string"
                },
                "headers": {
                    "description": "HTTP headers to include",
                    "items": {"$ref": "#/definitions/KeyValueInput"},
                    "type": "array"
                }
            },
            "required": ["type", "url"],
            "type": "object"
        },
        "PositionalArgument": {
            "properties": {
                "type": {
                    "enum": ["positional"],
                    "type": "string"
                },
                "value": {
                    "description": "The value for the input.",
                    "type": "string"
                }
            },
            "required": ["type", "value"],
            "type": "object"
        },
        "KeyValueInput": {
            "properties": {
                "name": {
                    "description": "Name of the header or environment variable.",
                    "type": "string"
                },
                "value": {
                    "description": "The value for the input.",
                    "type": "string"
                }
            },
            "required": ["name"],
            "type": "object"
        }
    },
    "required": ["servers"],
    "type": "object"
}


def main():
    registry_file = sys.argv[1] if len(sys.argv) > 1 else "mcp-registry.json"
    
    print(f"Validating {registry_file} against MCP registry schema...")
    
    # Load the registry file
    try:
        with open(registry_file, 'r', encoding='utf-8') as f:
            registry_data = json.load(f)
        print(f"✅ JSON is valid and parseable")
    except json.JSONDecodeError as e:
        print(f"❌ Invalid JSON: {e}")
        sys.exit(1)
    except FileNotFoundError:
        print(f"❌ File not found: {registry_file}")
        sys.exit(1)
    
    # Validate against schema
    try:
        validate(instance=registry_data, schema=SCHEMA)
        print(f"✅ Schema validation passed")
    except ValidationError as e:
        print(f"❌ Schema validation failed: {e.message}")
        print(f"   Path: {' -> '.join(str(p) for p in e.path)}")
        sys.exit(1)
    
    # Additional checks
    servers = registry_data.get("servers", [])
    print(f"✅ Found {len(servers)} server(s)")
    
    for i, entry in enumerate(servers):
        server = entry.get("server", {})
        name = server.get("name", "unknown")
        desc = server.get("description", "")
        version = server.get("version", "")
        packages = server.get("packages", [])
        
        print(f"   Server {i+1}: {name}")
        print(f"      Description: {desc[:50]}...")
        print(f"      Version: {version}")
        print(f"      Packages: {len(packages)}")
        
        for pkg in packages:
            print(f"         - {pkg.get('registryType')}: {pkg.get('identifier')}")
    
    print("\n✅ All validations passed!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
