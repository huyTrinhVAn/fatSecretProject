output "api_url" {
  description = "Function URL. POST /ask with header x-api-key (see infra/.api_key)."
  value       = aws_lambda_function_url.api.function_url
}

output "egress_ip" {
  description = "Add this IP to the fatsecret IP Restrictions page (can take up to 24 h)."
  value       = aws_eip.nat.public_ip
}

output "logs" {
  value = aws_cloudwatch_log_group.lambda.name
}
