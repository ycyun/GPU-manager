# vm-manager CLI 사용 설명서 및 XML 템플릿 가이드 (VM_MANAGER_MANUAL.md)

`vm-manager`는 Rocky 9.7, Ubuntu 24.04, Windows 11 가상머신(VM)을 생성하고, `gpu-manager`에서 할당받은 PCI Passthrough 장치나 vGPU/MIG mdev 장치를 동적으로 Attach/Detach하는 VM 관리 전용 툴입니다.

---

## 1. 주요 CLI 명령어 명세

### (1) 가상머신 생성 (`vm-manager create`)
```bash
vm-manager create \
  --name demo-rocky9 \
  --os rocky9 \
  --ram 32G \
  --cpu 8 \
  --disk-size 100G \
  --storage /mnt/glue-gfs/vm-images
```

### (2) GPU 장착 (`vm-manager attach-gpu`)
- **Direct PCIe Passthrough (Case 1 & Case 2)**:
  ```bash
  vm-manager attach-gpu --name demo-rocky9 --mode passthrough --pci 0000:3b:00.0
  ```
- **vGPU / MIG mdev (Case 3 & Case 4)**:
  ```bash
  vm-manager attach-gpu --name demo-rocky9 --mode mdev --uuid c9a81b23-8901-41de-9f12-123456789abc
  ```

### (3) GPU 탈착 (`vm-manager detach-gpu`)
```bash
vm-manager detach-gpu --name demo-rocky9 --uuid c9a81b23-8901-41de-9f12-123456789abc
```

---

## 2. Guest OS별 XML 튜닝 파라미터

| Guest OS | Machine Type | KVM Hidden State | Hugepages / Locked Mem | UEFI / TPM 2.0 |
| :--- | :--- | :--- | :--- | :--- |
| **Rocky Linux 9.7** | `pc-q35-rhel9.4.0` | `<kvm><hidden state='on'/></kvm>` | `<memoryBacking><locked/></memoryBacking>` | BIOS 또는 OVMF |
| **Ubuntu 24.04** | `pc-q35-9.0` | `<kvm><hidden state='on'/></kvm>` | `<memoryBacking><locked/></memoryBacking>` | BIOS 또는 OVMF |
| **Windows 11** | `pc-q35-9.0` | `<kvm><hidden state='on'/></kvm>` | `<memoryBacking><locked/></memoryBacking>` | **OVMF UEFI + TPM 2.0 필수** |
