"""Build a single CloudFormation file. No artifact bucket or SAM CLI needed."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def ref(key):
    return {"Ref": key}


def arn(key):
    return {"Fn::GetAtt": [key, "Arn"]}


def sub(value):
    return {"Fn::Sub": value}


def allow(actions, resources):
    return {"Effect": "Allow", "Action": actions, "Resource": resources}


def role(names, extra=()):
    policy = [
        allow(
            ["logs:CreateLogStream", "logs:PutLogEvents"],
            [arn(name + "Logs") for name in names],
        ),
        *extra,
    ]
    return {
        "Type": "AWS::IAM::Role",
        "Properties": {
            "AssumeRolePolicyDocument": {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "lambda.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ],
            },
            "Policies": [
                {
                    "PolicyName": "Runtime",
                    "PolicyDocument": {"Version": "2012-10-17", "Statement": policy},
                }
            ],
        },
    }


def build():
    resources = {}

    def resource(key, kind, **props):
        resources[key] = {"Type": "AWS::" + kind, "Properties": props}

    services = ["Full", "Degraded", "Minimum"]
    resource(
        "State",
        "DynamoDB::Table",
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
    )
    resources["ServiceRole"] = role(services)
    resources["RouterRole"] = role(
        ["Router"],
        [
            allow(["lambda:InvokeFunction"], [arn(k) for k in services]),
            allow(["dynamodb:GetItem", "dynamodb:PutItem"], arn("State")),
        ],
    )
    for key in [*services, "Router"]:
        router = key == "Router"
        fn_name = "${AWS::StackName}-" + key.lower()
        resource(
            key + "Logs",
            "Logs::LogGroup",
            LogGroupName=sub("/aws/lambda/" + fn_name),
            RetentionInDays=7,
        )
        code = (ROOT / "src" / ("router.py" if router else "services.py")).read_text(
            encoding="utf8"
        )
        resource(
            key,
            "Lambda::Function",
            FunctionName=sub(fn_name),
            Runtime="python3.13",
            Code={"ZipFile": code},
            Handler="index." + ("handler" if router else key.lower()),
            Role=arn("RouterRole" if router else "ServiceRole"),
            Timeout=20 if router else 3,
            MemorySize=256 if router else 128,
        )
        if router:
            variables = {f"LEVEL_{i}": ref(k) for i, k in enumerate(services, 1)}
            variables.update(TABLE=ref("State"), STACK=ref("AWS::StackName"))
            resources[key]["Properties"]["Environment"] = {"Variables": variables}
    resource(
        "Api", "ApiGatewayV2::Api", Name=ref("AWS::StackName"), ProtocolType="HTTP"
    )
    resource(
        "Integration",
        "ApiGatewayV2::Integration",
        ApiId=ref("Api"),
        IntegrationType="AWS_PROXY",
        IntegrationUri=arn("Router"),
        PayloadFormatVersion="2.0",
        TimeoutInMillis=24000,
    )
    resource(
        "Invoke",
        "Lambda::Permission",
        Action="lambda:InvokeFunction",
        FunctionName=ref("Router"),
        Principal="apigateway.amazonaws.com",
        SourceArn=sub(
            "arn:${AWS::Partition}:execute-api:${AWS::Region}:${AWS::AccountId}:${Api}/prod/POST/service-api"
        ),
    )
    resource(
        "Route",
        "ApiGatewayV2::Route",
        ApiId=ref("Api"),
        RouteKey="POST /service-api",
        AuthorizationType="AWS_IAM",
        Target={"Fn::Join": ["/", ["integrations", ref("Integration")]]},
    )
    resource(
        "Stage",
        "ApiGatewayV2::Stage",
        ApiId=ref("Api"),
        StageName="prod",
        AutoDeploy=True,
        DefaultRouteSettings={"ThrottlingRateLimit": 5, "ThrottlingBurstLimit": 10},
    )
    resources["Stage"]["DependsOn"] = ["Route", "Invoke"]
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "M3 resilience lab",
        "Resources": resources,
        "Outputs": {
            "Endpoint": {"Value": sub("${Api.ApiEndpoint}/prod/service-api")},
            "RouterLogs": {"Value": ref("RouterLogs")},
            "InvokeResource": {
                "Value": sub(
                    "arn:${AWS::Partition}:execute-api:${AWS::Region}:${AWS::AccountId}:${Api}/prod/POST/service-api"
                )
            },
        },
    }


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
