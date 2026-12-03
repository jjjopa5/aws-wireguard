# Manual full-tunnel on its own instance and Elastic IP in the Virginia subnet.
resource "aws_instance" "full" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.main.id
  vpc_security_group_ids = [aws_security_group.wireguard.id]
  key_name               = aws_key_pair.wireguard.key_name
  ipv6_address_count     = 1

  user_data = <<-CLOUD
    #cloud-config
    package_update: true
    packages: [wireguard]
    write_files:
      - path: /etc/sysctl.d/99-wireguard.conf
        content: |
          net.ipv4.ip_forward=1
          net.ipv6.conf.all.forwarding=1
    runcmd:
      - [sysctl, -p, /etc/sysctl.d/99-wireguard.conf]
  CLOUD

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_size_gb
    delete_on_termination = true
    encrypted             = true
  }

  lifecycle {
    ignore_changes = [ami, user_data]
  }

  tags = { Name = "wireguard-virginia-full" }
}

resource "aws_eip" "full" {
  domain = "vpc"
  tags   = { Name = "wireguard-virginia-full" }
}

resource "aws_eip_association" "full" {
  instance_id   = aws_instance.full.id
  allocation_id = aws_eip.full.id
}

output "full_server_ip" {
  value = aws_eip.full.public_ip
}
